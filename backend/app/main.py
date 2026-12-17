from __future__ import annotations

import json
import logging
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import audit
from .brand import BRAND
from .authz import authorize
from .rbac import ATOM_SET, atoms_for_role, is_repo_atom, is_valid_role, principal_for_key, principal_for_user
from .agentkeys import (
    AGENT_KEY_PREFIX,
    AGENT_KEY_SCOPES,
    MAX_AGENT_KEYS,
    AgentKeyDenied,
    AgentOwner,
    AgentKeyError,
    generate_agent_key,
    key_hint,
    parse_scopes,
    resolve_agent_bearer,
)
from .auth import AuthService, utc_iso
from .config import settings, validate_repo_id
from .library_db import library_database_state
from .database import INTEGRITY_ERRORS, Database
from .downloads import DownloadManager
from .deletion import (
    DeletionError,
    build_deletion_proposal,
    delete_selected_files,
    delete_whole_copy,
)
from .hub_service import HubService
from .providers import provider_spec
from .sources import SourceConfigError, build_sources
from .indexer import LocalModelIndexer
from .locations import StorageLocation, find_location, parse_locations
from .mcp_server import McpServices, handle_mcp_message, parse_error_response
from .moves import MoveError, apply_move, build_move_plan
from .verify import VerifyError, verify_copy
from .manifests import read_manifest
from .updates import (
    UpdateApplyError,
    UpdateDiffError,
    apply_paths,
    build_update_diff,
    exact_patterns,
)
from .storage import create_model_storage
from .uploads import UploadManager
from .watch import WatchError, WatchPoller, build_watch_payload, ensure_watch

database = Database(settings.database_target)
sources = build_sources(settings)
hub = HubService(settings, sources)
indexer = LocalModelIndexer(settings, database)
model_storage = create_model_storage(settings)
logger = logging.getLogger(__name__)
downloads = DownloadManager(settings, database, hub, indexer, model_storage, sources=sources)
auth = AuthService(settings, database)
uploads = UploadManager(settings, database, indexer, model_storage)

def fetch_watch_sha(repo_id: str, source: str | None = None) -> str | None:
    profile = sources.resolve(source)
    return hub.model_summary(repo_id, source=profile.id).get("sha")

watch_poller = WatchPoller(settings, database, fetch_watch_sha)

# Filesystem storage locations (admin-declared allowlist; MODEL_STORAGE is
# always the implicit "primary"). Parsing is eager so an unusable allowlist
# stops startup with a precise message instead of dropping a root silently.
locations, primary_location_name = parse_locations(
    settings.locations_json,
    default_root=settings.model_storage,
)
indexer.set_locations(locations)

def model_root(model: dict[str, Any]) -> Path:
    """Resolve a stored copy's directory through its declared location.

    Every writer derives relative_path inside its root; this assertion
    keeps a hand-edited database row from pointing anywhere else.
    """
    declared = find_location(locations, model.get("location"))
    root = (declared or locations[0]).root
    target = (root / model["relative_path"]).resolve()
    resolved_root = root.resolve()
    if target != resolved_root and resolved_root not in target.parents:
        raise ValueError("A storage record pointed outside its declared location.")
    return target

_LAYOUT_MIGRATION_PENDING = False

def _detect_layout_migration_pending() -> bool:
    try:
        for row in database.list_local_models():
            if row.get("storage_backend") != "filesystem":
                continue
            source = row.get("source") or "huggingface"
            if not str(row.get("relative_path") or "").startswith(f"{source}/"):
                return True
    except Exception:
        return False
    return False

def refresh_model_index() -> dict[str, Any]:
    global _LAYOUT_MIGRATION_PENDING
    result = indexer.scan()
    remote_models: list[dict[str, Any]] = []
    remote_error = None
    if model_storage.remote:
        try:
            remote_models = model_storage.discover_repositories()
            for model in remote_models:
                if model.get("source") == "user-upload":
                    owner_id = model.get("owner_id")
                    if (
                        not owner_id
                        or not database.get_owned_repository(model["repo_id"], owner_id)
                    ):
                        continue
                indexer.index_remote(model)
        except Exception as error:
            remote_error = (str(error).strip() or error.__class__.__name__)[:500]
    models = database.list_local_models()
    _LAYOUT_MIGRATION_PENDING = _detect_layout_migration_pending()
    return {
        "count": len(models),
        "models": models,
        "local_count": result["count"],
        "remote_count": len(remote_models),
        "remote_error": remote_error,
        "scanned_at": result["scanned_at"],
    }

@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_deployment_posture()
    settings.ensure_directories()
    database.initialize()
    auth.ensure_local_user()
    await run_in_threadpool(refresh_model_index)
    downloads.resume_unfinished()
    watch_poller.start()
    yield
    downloads.shutdown()
    watch_poller.stop()
    hub.close()

app = FastAPI(
    title=f"{BRAND.display_name} API",
    version=settings.app_version,
    lifespan=lifespan,
    # The schema is public shape only in the code; serving the interactive
    # explorer unauthenticated was the one doc leak left. Operators read
    # the code; the API surface is small and named.
    docs_url=None,
    redoc_url=None,
    # The comment above claimed the schema was closed; it was not —
    # FastAPI serves /openapi.json unconditionally otherwise. Closing it:
    # the API surface is named in docs and code, not enumerated for anyone.
    openapi_url=None,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=[
        "Content-Type",
        "Authorization",
        "X-CSRF-Token",
        "Upload-Offset",
        "Upload-Length",
    ],
)

@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if settings.content_security_policy:
        response.headers["Content-Security-Policy"] = settings.content_security_policy
    return response

@app.middleware("http")
async def refuse_cross_origin_writes(request: Request, call_next):
    """Origin belt-and-braces beside the CSRF guard.

    SameSite plus the double-submit token carry the protection; this
    refuses the case the day a future client ships without them: a
    state-changing request that carries our session cookie while naming
    a foreign Origin is not ours to act on. No Origin header (curl,
    same-origin form posts) checks nothing.
    """
    if (
        settings.origin_check
        and request.method not in SAFE_REQUEST_METHODS
        and auth.cookie_name in request.cookies
    ):
        origin = request.headers.get("origin")
        if origin:
            foreign = urlsplit(origin).netloc
            if foreign and foreign != request.headers.get("host", ""):
                return JSONResponse(
                    {"detail": "Cross-origin writes are refused."}, status_code=403
                )
    return await call_next(request)

@app.middleware("http")
async def agent_key_audit(request: Request, call_next):
    """Record one audit row per agent-key request, outcome included."""
    response = await call_next(request)
    agent_key = getattr(request.state, "agent_key", None)
    if agent_key:
        await run_in_threadpool(
            database.record_agent_key_event,
            {
                "id": uuid.uuid4().hex,
                "key_id": agent_key["id"],
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "tool": getattr(request.state, "tool", None),
                "tool_outcome": getattr(request.state, "tool_outcome", None),
                "created_at": utc_iso(),
            },
        )
    return response

@app.middleware("http")
async def request_context(request: Request, call_next):
    request.state.request_id = uuid.uuid4().hex
    client = request.client
    request.state.client_ip = client.host if client else None
    return await call_next(request)


class SetRepoGrantsRequest(BaseModel):
    principal_type: Literal["user", "group"]
    principal_id: str = Field(min_length=1, max_length=64)
    atoms: list[str] = Field(min_length=1, max_length=4)

class CreateGroupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=500)
    atoms: list[str] = Field(default_factory=list, max_length=64)

class UpdateGroupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=500)
    atoms: list[str] = Field(default_factory=list, max_length=64)

class AddGroupMemberRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)

class CredentialsRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)

class SetupRequest(CredentialsRequest):
    display_name: str = Field(default="", max_length=80)

class CreateUserRequest(SetupRequest):
    role: Literal["member", "viewer"] = "member"


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)

class DownloadRequest(BaseModel):
    repo_id: str
    revision: str = Field(default="main", max_length=200)
    mode: Literal["full", "safetensors", "gguf", "metadata", "custom"] = "full"
    gguf_path: str = Field(default="", max_length=300)
    exclude_unsafe: bool = False
    include_patterns: list[str] = Field(default_factory=list, max_length=50)
    exclude_patterns: list[str] = Field(default_factory=list, max_length=50)
    watch: bool = True  # downloading subscribes; opting out keeps an existing watch
    source: str | None = Field(default=None, max_length=32)

    @field_validator("repo_id")
    @classmethod
    def repo_is_valid(cls, value: str) -> str:
        return validate_repo_id(value)

    @field_validator("include_patterns", "exclude_patterns")
    @classmethod
    def patterns_are_bounded(cls, values: list[str]) -> list[str]:
        cleaned = []
        for value in values:
            item = value.strip()
            if len(item) > 200:
                raise ValueError("File patterns must be 200 characters or fewer.")
            if item:
                cleaned.append(item)
        return cleaned

class CollectionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=240)

class SavedModelRequest(BaseModel):
    repo_id: str
    source: str | None = None
    note: str = Field(default="", max_length=1000)
    collection_ids: list[str] = Field(default_factory=list, max_length=50)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("repo_id")
    @classmethod
    def saved_repo_is_valid(cls, value: str) -> str:
        return validate_repo_id(value)

class RepositoryRequest(BaseModel):
    slug: str = Field(min_length=1, max_length=96)
    description: str = Field(default="", max_length=500)
    visibility: Literal["private", "shared"] = "private"

class RepositoryUpdateRequest(BaseModel):
    description: str = Field(default="", max_length=500)
    visibility: Literal["private", "shared"] = "private"

class DeleteRepositoryRequest(BaseModel):
    confirmation: str = Field(min_length=1, max_length=200)

def session_for_request(request: Request) -> dict[str, Any] | None:
    return auth.session(request.cookies.get(auth.cookie_name))

def require_user(request: Request) -> dict[str, Any]:
    if auth.setup_required():
        raise HTTPException(status_code=428, detail="Create the owner account first.")
    session = session_for_request(request)
    if not session or not session.get("user"):
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    request.state.auth_session = session
    return session["user"]

def requires(atom: str):
    """Atom-gated dependency: authenticate, enforce CSRF for
    cookie-session writes, authorize one atom."""

    def dependency(request: Request) -> dict[str, Any]:
        header = request.headers.get("authorization") or ""
        if header.startswith(f"Bearer {AGENT_KEY_PREFIX}"):
            try:
                context = resolve_agent_bearer(header[7:].strip(), database, ())
            except AgentKeyDenied as error:
                audit.audit_event(
                    database,
                    settings,
                    principal_kind="agent",
                    principal_id=None,
                    action=atom,
                    outcome="deny",
                    reason=error.message,
                    client_ip=request.state.client_ip,
                    request_id=request.state.request_id,
                )
                raise HTTPException(status_code=error.status, detail=error.message) from error
            request.state.agent_key = context["key"]
            database.touch_agent_key(context["key"]["id"], utc_iso())
            principal = principal_for_key(context["key"], context["user"])
            grant = authorize(
                principal, atom, database=database, settings=settings,
                resource=request.url.path,
                client_ip=request.state.client_ip,
                request_id=request.state.request_id,
            )
            if not grant:
                raise HTTPException(
                    status_code=403,
                    detail="This agent key does not grant that action.",
                )
            return AgentOwner(context["user"], context["key"]["id"], request)
        user = require_user(request)
        if request.method not in SAFE_REQUEST_METHODS:
            session = request.state.auth_session
            if not auth.verify_csrf(session, request.headers.get("X-CSRF-Token")):
                raise HTTPException(status_code=403, detail="Security token is missing or expired.")
        principal = principal_for_user(
            user, database.effective_atoms_for_user(user["id"])
        )
        grant = authorize(
            principal, atom, database=database, settings=settings,
            resource=request.url.path,
            client_ip=request.state.client_ip,
            request_id=request.state.request_id,
        )
        if not grant:
            raise HTTPException(status_code=403, detail="You don't have permission to perform this action.")
        return user

    dependency.atom = atom
    return dependency

def session_write(request: Request) -> dict[str, Any]:
    """Self-service writes: any authenticated account, CSRF enforced,
    no atom. Deliberately outside policy."""
    user = require_user(request)
    if request.method not in SAFE_REQUEST_METHODS:
        session = request.state.auth_session
        if not auth.verify_csrf(session, request.headers.get("X-CSRF-Token")):
            raise HTTPException(status_code=403, detail="Security token is missing or expired.")
    if getattr(settings, "audit_log_enabled", False):
        audit.audit_event(
            database, settings, principal_kind="user", principal_id=user.get("id"),
            action="self:write", outcome="allow",
            resource=request.url.path,
            client_ip=request.state.client_ip,
            request_id=request.state.request_id,
        )
    return user

session_write.self_service = True  # noqa: E501
CurrentUser = Annotated[dict[str, Any], Depends(require_user)]
SessionWrite = Annotated[dict[str, Any], Depends(session_write)]

SAFE_REQUEST_METHODS = ("GET", "HEAD")

def scoped_agent_dependency(*required_scopes: str):
    """Authenticate an agent-callable endpoint by key or by session.

    A bearer key opens the door when it carries every required scope and
    acts with its owner's identity. Session callers keep the ordinary
    rules — sign-in and CSRF on writes — unchanged.
    """

    def dependency(request: Request) -> dict[str, Any]:
        header = request.headers.get("authorization") or ""
        if header.startswith(f"Bearer {AGENT_KEY_PREFIX}"):
            try:
                context = resolve_agent_bearer(header[7:].strip(), database, required_scopes)
            except AgentKeyDenied as error:
                audit.audit_event(
                    database,
                    settings,
                    principal_kind="agent",
                    principal_id=None,
                    action=f"scope:{','.join(required_scopes)}" if required_scopes else "mcp:authenticate",
                    outcome="deny",
                    reason=error.message,
                    client_ip=request.state.client_ip,
                    request_id=request.state.request_id,
                )
                raise HTTPException(status_code=error.status, detail=error.message) from error
            request.state.agent_key = context["key"]
            database.touch_agent_key(context["key"]["id"], utc_iso())
            return AgentOwner(context["user"], context["key"]["id"], request)
        user = require_user(request)
        if request.method not in SAFE_REQUEST_METHODS:
            # MCP carries reads and writes over POST. Check CSRF here and
            # evaluate the selected tool's permission at dispatch.
            session = request.state.auth_session
            if not auth.verify_csrf(session, request.headers.get("X-CSRF-Token")):
                raise HTTPException(
                    status_code=403, detail="Security token is missing or expired."
                )
        return user

    return dependency

ModelsRead = Annotated[dict[str, Any], Depends(requires("models:read"))]
ModelsDownload = Annotated[dict[str, Any], Depends(requires("models:download"))]
LibraryMove = Annotated[dict[str, Any], Depends(requires("library:move"))]
LibraryDelete = Annotated[dict[str, Any], Depends(requires("library:delete"))]
LibraryScan = Annotated[dict[str, Any], Depends(requires("library:scan"))]
NotesWrite = Annotated[dict[str, Any], Depends(requires("notes:write"))]
KeysAdmin = Annotated[dict[str, Any], Depends(requires("keys:admin"))]
SettingsAdmin = Annotated[dict[str, Any], Depends(requires("settings:admin"))]
UsersAdmin = Annotated[dict[str, Any], Depends(requires("users:admin"))]
UploadsCreate = Annotated[dict[str, Any], Depends(requires("uploads:create"))]
UploadsManage = Annotated[dict[str, Any], Depends(requires("uploads:manage"))]
AuditRead = Annotated[dict[str, Any], Depends(requires("audit:read"))]
# MCP: the endpoint authenticates any valid key or session; per-tool
# authorization uses key scopes or the account's effective permissions.
McpCaller = Annotated[dict[str, Any], Depends(scoped_agent_dependency())]

def mcp_services() -> McpServices:
    """One request-scoped view of the application's services."""
    return McpServices(
        database=database,
        hub=hub,
        downloads=downloads,
        indexer=indexer,
        model_storage=model_storage,
        settings=settings,
        rescan_index=refresh_model_index,
        tracked_update_diff=tracked_update_diff,
        watch_ensure=watch_ensure_for_user,
        upload_allowed=_upload_allowed,
        locations=list(locations),
    )

def set_session_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        auth.cookie_name,
        raw_token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.cookies_secure,
        samesite="lax",
        path="/",
    )

TRANSPORT_WARNING = (
    "Sign-ins will not stick: this deployment marks its cookies Secure but is served "
    "over plain HTTP. Put TLS in front, or acknowledge the tradeoff with "
    "ALLOW_INSECURE_COOKIES=true and restart."
)

def transport_warning_for(
    request: Request, settings_snapshot: Any = None
) -> str | None:
    """The posture banner's text, populated only when reality disagrees.

    uvicorn's proxy-headers support rewrites the scheme from
    X-Forwarded-Proto, so behind a TLS proxy this stays None even
    when the traffic arrived over the LAN.
    """
    snapshot = settings_snapshot or settings
    if not snapshot.cookies_secure:
        return None
    if request.url.scheme == "https":
        return None
    return TRANSPORT_WARNING

def ensure_deployment_posture(settings_snapshot: Any = None) -> None:
    """Startup refusals for configurations nobody should run by accident.

    Disabling accounts removes sign-in from a deployment that proxies
    model downloads on the owner's behalf; that remains possible, but
    only with an explicit acknowledgment at the same place the rest of
    the posture lives.
    """
    snapshot = settings_snapshot or settings
    if not snapshot.accounts_enabled and not snapshot.allow_accountless:
        raise RuntimeError(
            "ACCOUNTS_ENABLED=false requires an explicit safety acknowledgment: "
            "set ALLOW_ACCOUNTLESS=true as well. Without accounts, anyone who "
            "can reach this deployment drives its downloads and storage."
        )

def auth_payload(session: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "accounts_enabled": settings.accounts_enabled,
        "setup_required": auth.setup_required(),
        "user": session.get("user") if session else None,
        "csrf_token": session.get("csrf_token") if session else None,
    }

@app.get("/api/health")
def health(request: Request) -> dict:
    settings.ensure_directories()
    usage = shutil.disk_usage(settings.model_storage)
    object_storage = model_storage.health()
    signed_in = bool((session_for_request(request) or {}).get("user"))
    storage = {
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
        "writable": os_access_writable(settings.model_storage),
    }
    # The absolute storage path is deployment topology; that belongs to
    # the operator, not to anyone who can reach the sign-in screen.
    if signed_in:
        storage["path"] = str(settings.model_storage)
    library_db_state = library_database_state(
        database.backend, settings.data_dir, database.path
    )
    return {
        "status": "ok" if object_storage["connected"] else "degraded",
        "app": settings.app_name,
        "version": settings.app_version,
        "database_backend": database.backend,
        "library_db": {
            "active_file": library_db_state.active_file,
            "legacy_file": library_db_state.legacy_name,
            "legacy_mtime": library_db_state.legacy_mtime,
            "legacy_bytes": library_db_state.legacy_bytes,
        }
        if signed_in and library_db_state.legacy_name
        else None,
        "storage": storage,
        "object_storage": object_storage,
        "hf_token_configured": bool(settings.hf_token),
        "hf_endpoint": settings.hf_endpoint,
        "sources": sources.health_payload(),
        "primary_source": sources.primary_id,
        "layout_migration_pending": _LAYOUT_MIGRATION_PENDING,
        "accounts_enabled": settings.accounts_enabled,
        "upload_chunk_bytes": settings.upload_chunk_mb * 1024**2,
        "max_upload_size_bytes": settings.max_upload_size_gb * 1024**3,
    }

def os_access_writable(path: Path) -> bool:
    try:
        probe = path / BRAND.fs_probe_filename
        probe.touch(exist_ok=True)
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False

@app.get("/api/auth/status")
def auth_status(request: Request) -> dict:
    payload = auth_payload(session_for_request(request))
    payload["transport_warning"] = transport_warning_for(request)
    return payload

@app.post("/api/auth/setup", status_code=201)
def setup_account(payload: SetupRequest, response: Response) -> dict:
    if not settings.accounts_enabled:
        raise HTTPException(status_code=409, detail="Accounts are disabled.")
    if not auth.setup_required():
        raise HTTPException(status_code=409, detail="The owner account already exists.")
    try:
        user = auth.create_owner(payload.username, payload.display_name, payload.password)
    except (ValueError, *INTEGRITY_ERRORS) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    raw_token, csrf_token = auth.create_session(user["id"])
    set_session_cookie(response, raw_token)
    return auth_payload({"user": user, "csrf_token": csrf_token})

@app.post("/api/auth/login")
def login(payload: CredentialsRequest, request: Request, response: Response) -> dict:
    if not settings.accounts_enabled:
        raise HTTPException(status_code=409, detail="Accounts are disabled.")
    client = request.client.host if request.client else "unknown"
    try:
        user = auth.authenticate(
            payload.username, payload.password, f"{client}:{payload.username.lower()}"
        )
    except ValueError as error:
        raise HTTPException(status_code=429, detail=str(error)) from error
    if not user:
        raise HTTPException(status_code=401, detail="Username or password is incorrect.")
    raw_token, csrf_token = auth.create_session(user["id"])
    set_session_cookie(response, raw_token)
    public_user = database.get_user(user["id"], include_secret=False)
    return auth_payload({"user": public_user, "csrf_token": csrf_token})

@app.post("/api/auth/logout")
def logout(request: Request, response: Response, _: SessionWrite) -> dict:
    auth.revoke(request.cookies.get(auth.cookie_name))
    response.delete_cookie(auth.cookie_name, path="/")
    return {"status": "signed_out"}

@app.get("/api/users")
def list_users(request: Request, user: CurrentUser) -> dict:
    principal = principal_for_user(user, database.effective_atoms_for_user(user["id"]))
    # This permission covers the full directory. Self lookup remains available.
    if not authorize(
        principal, "users:admin", database=database, settings=settings, action="users:directory",
        resource=request.url.path, client_ip=request.state.client_ip,
        request_id=request.state.request_id,
    ):
        return {"items": [user]}
    return {"items": database.list_users()}

@app.post("/api/users", status_code=201)
def create_user(payload: CreateUserRequest, _: UsersAdmin) -> dict:
    try:
        return auth.create_user(
            payload.username, payload.display_name, payload.password, role=payload.role
        )
    except (ValueError, *INTEGRITY_ERRORS) as error:
        detail = (
            "That username is already in use."
            if isinstance(error, INTEGRITY_ERRORS)
            else str(error)
        )
        raise HTTPException(status_code=400, detail=detail) from error

@app.patch("/api/account/password")
def change_password(
    payload: PasswordChangeRequest, request: Request, user: SessionWrite
) -> dict:
    raw_token = request.cookies.get(auth.cookie_name)
    if not raw_token or not settings.accounts_enabled:
        raise HTTPException(
            status_code=409,
            detail="Password changes are unavailable when accounts are disabled.",
        )
    try:
        auth.change_password(
            user["id"], payload.current_password, payload.new_password, raw_token
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return {"status": "password_changed"}

@app.get("/api/hub/models")
async def search_hub_models(
    user: ModelsRead,
    search: Annotated[str, Query(max_length=200)] = "",
    sort: Literal["trending", "downloads", "updated", "likes"] = "trending",
    task: Annotated[str, Query(max_length=100)] = "",
    library: Annotated[str, Query(max_length=100)] = "",
    app_filter: Annotated[str, Query(alias="app", max_length=100)] = "",
    parameters: Annotated[str, Query(max_length=100)] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 30,
    source: Annotated[str, Query(max_length=32)] = "",
) -> dict:
    try:
        profile = sources.resolve(source or None)
    except SourceConfigError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    try:
        items = await run_in_threadpool(
            hub.search_models,
            search,
            sort,
            task,
            library,
            app_filter,
            parameters,
            limit,
            source=profile.id,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        logger.exception("Hub search failed")
        raise HTTPException(
            status_code=502, detail=f"{profile.display_name} Hub request failed."
        ) from error
    local_ids = {
        model["repo_id"]
        for model in database.list_local_models()
        if model.get("source") == profile.id
    }
    saved_ids = database.saved_repo_ids(user["id"], source=profile.id)
    for item in items:
        item["local"] = item["id"] in local_ids
        item["saved"] = item["id"] in saved_ids
        item["source"] = profile.id
    return {"items": items, "count": len(items), "source": profile.id}

@app.get("/api/hub/gguf-range")
async def hub_gguf_range(
    request: Request,
    _: CurrentUser,
    repo_id: Annotated[str, Query(max_length=200)],
    filename: Annotated[str, Query(max_length=500)],
    revision: Annotated[str, Query(max_length=200)] = "main",
    source: Annotated[str, Query(max_length=32)] = "",
) -> Response:
    try:
        profile = sources.resolve(source or None)
    except SourceConfigError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    try:
        result = await run_in_threadpool(
            hub.read_gguf_range,
            repo_id,
            filename,
            revision,
            request.headers.get("Range"),
            source=profile.id,
        )
        return Response(
            content=result["content"],
            status_code=result["status_code"],
            media_type="application/octet-stream",
            headers=result["headers"],
        )
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=416, detail=str(error)) from error
    except Exception as error:
        logger.exception("GGUF range read failed for %s/%s", repo_id, filename)
        raise HTTPException(
            status_code=502, detail="Unable to read GGUF metadata."
        ) from error

@app.get("/api/hub/models/{repo_id:path}")
async def hub_model(
    repo_id: str,
    user: ModelsRead,
    revision: str = "main",
    source: Annotated[str, Query(max_length=32)] = "",
) -> dict:
    try:
        validated = validate_repo_id(repo_id)
        profile = sources.resolve(source or None)
    except (ValueError, SourceConfigError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    try:
        details = await run_in_threadpool(
            hub.model_details, validated, revision, source=profile.id
        )
        details["model_card"] = await run_in_threadpool(
            hub.read_model_card, validated, revision, source=profile.id
        )
        details["local"] = bool(
            database.find_local_models(validated, source=profile.id)
        )
        details["saved"] = validated in database.saved_repo_ids(
            user["id"], source=profile.id
        )
        details["siblings"] = [
            {"source": copy["source"], "size_bytes": copy["size_bytes"], "sha": copy.get("sha")}
            for copy in database.find_local_models(validated)
            if copy["source"] != profile.id
        ]
        details["source"] = profile.id
        return details
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        logger.exception("Hub model details failed for %s", repo_id)
        raise HTTPException(status_code=502, detail="Unable to load model.") from error

def can_access_download(download: dict[str, Any], user: dict[str, Any]) -> bool:
    return (
        download.get("user_id") == user["id"]
        or (user["role"] == "admin" and download.get("user_id") is None)
    )

@app.get("/api/downloads")
def list_downloads(user: ModelsRead) -> dict:
    items = database.list_downloads(
        user_id=user["id"], include_unowned=user["role"] == "admin"
    )
    return {
        "items": items,
        "active": sum(
            item["status"] in {"queued", "preparing", "downloading"} for item in items
        ),
    }

@app.get("/api/downloads/{download_id}")
def get_download(download_id: str, user: ModelsRead) -> dict:
    download = database.get_download(download_id)
    if not download or not can_access_download(download, user):
        raise HTTPException(status_code=404, detail="Download not found")
    return download

@app.post("/api/downloads", status_code=202)
def start_download(payload: DownloadRequest, user: ModelsDownload) -> dict:
    if database.get_owned_repository(payload.repo_id):
        raise HTTPException(
            status_code=409,
            detail="An account-owned repository already uses this storage path.",
        )
    sibling_notice = None
    requested_source = payload.source or sources.primary_id
    for copy in database.find_local_models(payload.repo_id):
        if copy.get("source") != requested_source:
            sibling_notice = f"Already stored from {copy['source']}."
            break
    try:
        job = downloads.queue(
            payload.repo_id,
            payload.revision,
            payload.mode,
            user_id=user["id"],
            gguf_path=payload.gguf_path,
            exclude_unsafe=payload.exclude_unsafe,
            custom_include=payload.include_patterns,
            custom_exclude=payload.exclude_patterns,
            source=payload.source,
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if payload.watch:
        # D13 default: a download subscribes its owner to upstream
        # change. Opt-out leaves any existing watch untouched.
        try:
            watch_ensure_for_user(payload.repo_id, user["id"], source=payload.source)
        except WatchError as error:
            result = {**job, "watch_error": str(error)}
            if sibling_notice:
                result["sibling_notice"] = sibling_notice
            return result
    if sibling_notice:
        return {**job, "sibling_notice": sibling_notice}
    return job

def watch_ensure_for_user(repo_id: str, user_id: str, source: str | None = None) -> dict[str, Any]:
    """The one subscription path shared by HTTP, MCP, and the app."""
    try:
        profile = sources.resolve(source)
    except Exception as error:
        raise WatchError(str(error)) from error
    if profile.provider not in {"huggingface", "modelscope"}:
        raise WatchError(f"Watching from source '{profile.id}' is not available.")
    resolved_source = profile.id
    try:
        validated = validate_repo_id(repo_id)
    except ValueError as error:
        raise WatchError(str(error)) from error
    copy = database.get_local_model(validated, source=resolved_source)
    snapshot = None
    if not copy:
        try:
            snapshot = hub.model_summary(validated, source=resolved_source)
        except Exception as error:
            raise WatchError(f"Upstream lookup failed: {error}") from error
    return ensure_watch(
        database,
        snapshot,
        validated,
        user_id,
        copy_sha=(copy or {}).get("sha"),
        clock=utc_iso,
        source=resolved_source,
    )

class ClearDownloadsRequest(BaseModel):
    ids: list[str] = Field(default_factory=list)


def _get_download_or_404(download_id: str, user: dict[str, Any]) -> dict:
    existing = database.get_download(download_id)
    if not existing or not can_access_download(existing, user):
        raise HTTPException(status_code=404, detail="Download not found")
    return existing


_DOWNLOAD_LIVE_STATUSES = {"queued", "preparing", "downloading", "paused"}


@app.post("/api/downloads/{download_id}/cancel")
def cancel_download(download_id: str, user: ModelsDownload) -> dict:
    _get_download_or_404(download_id, user)
    try:
        return downloads.cancel(download_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.post("/api/downloads/{download_id}/pause")
def pause_download(download_id: str, user: ModelsDownload) -> dict:
    _get_download_or_404(download_id, user)
    try:
        return downloads.pause(download_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.post("/api/downloads/{download_id}/resume")
def resume_download(download_id: str, user: ModelsDownload) -> dict:
    _get_download_or_404(download_id, user)
    download = downloads.resume(download_id)
    if not download:
        raise HTTPException(status_code=404, detail="Download not found")
    if download["status"] != "queued":
        raise HTTPException(status_code=409, detail="Only paused downloads can be resumed.")
    return download


@app.post("/api/downloads/pause-all")
def pause_all_downloads(user: ModelsDownload) -> dict:
    return {"paused": downloads.pause_all()}


@app.post("/api/downloads/resume-all")
def resume_all_downloads(user: ModelsDownload) -> dict:
    return {"resumed": downloads.resume_all()}


@app.post("/api/downloads/{download_id}/restart")
def restart_download(download_id: str, user: ModelsDownload) -> dict:
    _get_download_or_404(download_id, user)
    download = downloads.restart(download_id)
    if not download or download["status"] != "queued":
        raise HTTPException(status_code=409, detail="Only failed downloads can be restarted.")
    return download


@app.post("/api/downloads/{download_id}/move-to-front")
def move_download_to_front(download_id: str, user: ModelsDownload) -> dict:
    _get_download_or_404(download_id, user)
    download = downloads.move_to_front(download_id)
    if not download or download["status"] != "queued":
        raise HTTPException(
            status_code=409, detail="Only queued downloads can be moved."
        )
    return download


@app.delete("/api/downloads/{download_id}")
def delete_download(download_id: str, user: ModelsDownload) -> dict:
    existing = _get_download_or_404(download_id, user)
    if existing["status"] in _DOWNLOAD_LIVE_STATUSES:
        raise HTTPException(
            status_code=409, detail="This download is still active; cancel it first."
        )
    database.delete_download(download_id)
    return {"deleted": True}


@app.post("/api/downloads/clear")
def clear_downloads(payload: ClearDownloadsRequest, user: ModelsDownload) -> dict:
    """Remove history records for the given ids. Files on disk stay;
    the Delete panel manages those."""
    deleted = 0
    for job_id in list(dict.fromkeys(payload.ids))[:500]:
        download = database.get_download(job_id)
        if not download or not can_access_download(download, user):
            continue
        if download["status"] in _DOWNLOAD_LIVE_STATUSES:
            continue
        if database.delete_download(job_id):
            deleted += 1
    return {"deleted": deleted}

@app.get("/api/local-models")
def local_models(
    user: ModelsRead,
    query: Annotated[str, Query(max_length=200)] = "",
    sort: Annotated[str, Query(max_length=40)] = "modified_at",
    order: Annotated[str, Query(max_length=4)] = "desc",
    favorited: bool = False,
    watching: bool = False,
    task: Annotated[str, Query(max_length=100)] = "",
    library: Annotated[str, Query(max_length=100)] = "",
    location: Annotated[str, Query(max_length=100)] = "",
    storage: Annotated[str, Query(max_length=20)] = "",
    source: Annotated[str, Query(max_length=32)] = "",
) -> dict:
    try:
        items = database.query_visible_local_models(
            user["id"],
            query=query,
            sort=sort,
            order=order,
            favorited=favorited,
            watching=watching,
            task=task,
            library=library,
            location=location,
            storage=storage,
            source=source,
        )
        facets = database.visible_local_model_facets(user["id"], query)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    is_admin = user["role"] == "admin"
    note_hits: dict[str, list[dict[str, Any]]] = {}
    if query:
        for hit in database.note_search_hits(user["id"], query, is_admin):
            key = f"{hit.get('source') or 'huggingface'}:{hit['repo_id']}"
            note_hits.setdefault(key, []).append(hit)
        if note_hits:
            matched = {f"{item.get('source') or 'huggingface'}:{item['repo_id']}" for item in items}
            for key in note_hits:
                if key in matched:
                    continue
                _, repo_id = key.split(":", 1)
                source = key.split(":", 1)[0]
                model = database.get_visible_local_model(user["id"], repo_id, source=source)
                if model:
                    items.append(model)
    if sort == "state":
        watches = {
            f"{row.get('source') or 'huggingface'}:{row['repo_id']}": row
            for row in database.list_watched_models(user["id"])
        }

        def state_rank(item: dict[str, Any]) -> int:
            key = f"{item.get('source') or 'huggingface'}:{item['repo_id']}"
            watch = watches.get(key)
            if watch and build_watch_payload(watch, item)["update_available"]:
                return 0
            return 1

        items.sort(key=lambda item: item["repo_id"])
        items.sort(key=state_rank, reverse=order.lower() == "desc")
    previews = database.note_previews(user["id"], is_admin)
    for item in items:
        key = f"{item.get('source') or 'huggingface'}:{item['repo_id']}"
        if key in note_hits:
            item["note_hits"] = note_hits[key]
        if key in previews:
            item["note_preview"] = previews[key]
    return {
        "items": items,
        "count": len(items),
        "total_bytes": sum(item["size_bytes"] for item in items),
        "facets": facets,
    }

@app.get("/api/locations")
def list_locations(_: ModelsRead) -> dict:
    return {
        "items": [location.to_payload() for location in locations],
        "primary": primary_location_name,
        "count": len(locations),
    }

class AgentKeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    scopes: list[str] = Field(min_length=1, max_length=8)
    # A key acts as the account it belongs to. An admin may mint for
    # another member; absent this, the key belongs to the caller.
    user_id: str | None = None

def public_agent_key(key: dict[str, Any]) -> dict[str, Any]:
    """The shareable view of a key: never its digest, never its raw token."""
    owner = key.get("user") or {}
    return {
        "id": key["id"],
        "name": key["name"],
        "key_hint": key["key_hint"],
        "scopes": key.get("scopes") or [],
        "created_at": key["created_at"],
        "last_used_at": key.get("last_used_at"),
        "revoked_at": key.get("revoked_at"),
        "user": {
            "id": owner.get("id"),
            "username": owner.get("username"),
            "display_name": owner.get("display_name"),
        },
    }

@app.get("/api/agent-keys")
def list_agent_keys_route(_: KeysAdmin) -> dict:
    return {
        "items": [public_agent_key(key) for key in database.list_agent_keys()],
        "scopes": AGENT_KEY_SCOPES,
        "max_active": MAX_AGENT_KEYS,
    }

@app.post("/api/agent-keys", status_code=201)
def create_agent_key_route(request: AgentKeyRequest, user: KeysAdmin) -> dict:
    try:
        scopes = parse_scopes(request.scopes)
    except AgentKeyError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    # The minted key acts as its owner's account; an admin picks that
    # account here (defaulting to their own).
    owner = user
    if request.user_id:
        looked = database.get_user(request.user_id, include_secret=False)
        if looked is None:
            raise HTTPException(status_code=400, detail="That user does not exist.")
        owner = looked
    if database.count_active_agent_keys() >= MAX_AGENT_KEYS:
        raise HTTPException(
            status_code=409,
            detail=f"At most {MAX_AGENT_KEYS} active agent keys are supported. Revoke one first.",
        )
    raw, digest = generate_agent_key()
    now = utc_iso()
    record = {
        "id": uuid.uuid4().hex,
        "name": request.name.strip(),
        "key_hash": digest,
        "key_hint": key_hint(raw),
        "scopes_json": json.dumps(scopes),
        "user_id": owner["id"],
        "created_at": now,
        "last_used_at": None,
        "revoked_at": None,
    }
    database.create_agent_key(record)
    return {
        "key": raw,  # shown exactly once; only the digest is stored
        "record": public_agent_key(
            {
                **record,
                "scopes": scopes,
                "user": {
                    "id": owner["id"],
                    "username": owner["username"],
                    "display_name": owner["display_name"],
                },
            }
        ),
    }

@app.delete("/api/agent-keys/{key_id}")
def revoke_agent_key_route(key_id: str, _: KeysAdmin) -> dict:
    if not database.revoke_agent_key(key_id, utc_iso()):
        raise HTTPException(
            status_code=404, detail="Agent API key not found or already revoked."
        )
    return {"status": "revoked"}

@app.delete("/api/agent-keys/{key_id}/purge")
def purge_agent_key_route(key_id: str, _: KeysAdmin) -> dict:
    """Retire a key from the record entirely: the row and its event
    history go, so the list stays a place for living credentials."""
    if not database.purge_agent_key(key_id):
        raise HTTPException(status_code=404, detail="Agent API key not found.")
    return {"status": "purged"}

@app.get("/api/agent-keys/{key_id}/events")
def agent_key_events_route(key_id: str, _: KeysAdmin, limit: int = 100) -> dict:
    key = database.get_agent_key(key_id)
    if not key:
        raise HTTPException(status_code=404, detail="Agent API key not found.")
    return {"items": database.list_agent_key_events(key_id, limit)}

def _validate_atoms(atoms: list[str]) -> list[str]:
    rejected = sorted(atom for atom in atoms if is_repo_atom(atom))
    if rejected:
        raise HTTPException(
            status_code=400,
            detail=f"repo: atoms are per-repository grants, not org-wide permissions: {', '.join(rejected)}. Grant them on a repository instead.",
        )
    unknown = sorted(set(atoms) - ATOM_SET)
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown atom(s): {', '.join(unknown)}.")
    if len(set(atoms)) != len(atoms):
        raise HTTPException(status_code=400, detail="Atom list contains duplicates.")
    return sorted(atoms)

def _validate_group_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Group name must not be empty.")
    return cleaned

def _group_payload(group: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": group["id"],
        "name": group["name"],
        "description": group["description"],
        "origin": group["origin"],
        "external_key": group["external_key"],
        "atoms": group["atoms"],
        "member_ids": group["member_ids"],
        "created_at": group["created_at"],
        "updated_at": group["updated_at"],
    }

def _audit_group(database: Any, settings: Any, request: Any, user: dict, action: str, outcome: str, reason: str | None = None) -> None:
    audit.audit_user_action(database, settings, request, user, action, outcome, reason)

@app.get("/api/admin/atoms")
def list_atoms_route(_: UsersAdmin) -> dict:
    return {"items": sorted(ATOM_SET)}

def _require_repo_manager(user: dict[str, Any], repo: dict[str, Any], atom: str = "repo:admin") -> None:
    """Owner, org admin, or a repo:<atom> grantee may manage this repository."""
    if repo["owner_id"] == user["id"] or user["role"] == "admin":
        return
    granted = database.repo_grant_atoms(repo["repo_id"], user["id"])
    org_atoms = {
        atom for atom in database.effective_atoms_for_user(user["id"])
        if not is_repo_atom(atom)
    }
    principal = principal_for_user(user, frozenset(org_atoms | granted))
    if not authorize(
        principal,
        atom,
        database=database,
        settings=settings,
        resource=repo["repo_id"],
    ):
        raise HTTPException(status_code=404, detail="Local model not found.")

@app.get("/api/groups")
def list_groups_minimal_route(user: CurrentUser) -> dict:
    with database.connect() as connection:
        rows = connection.execute(
            "SELECT id, name, origin FROM groups ORDER BY LOWER(name)"
        ).fetchall()
    return {"items": [dict(row) for row in rows]}

@app.get("/api/uploads/repositories/grants")
def list_repo_grants_route(repo_id: str, user: CurrentUser) -> dict:
    repo = database.get_owned_repository(validate_repo_id(repo_id))
    if not repo:
        raise HTTPException(status_code=404, detail="Local model not found.")
    _require_repo_manager(user, repo)
    grants = database.list_repo_grants(repo["repo_id"])
    with database.connect() as connection:
        users = {row["id"]: row["username"] for row in connection.execute(
            "SELECT id, username FROM users"
        ).fetchall()}
        groups = {row["id"]: row["name"] for row in connection.execute(
            "SELECT id, name FROM groups"
        ).fetchall()}
    items = [
        {
            "principal_type": grant["principal_type"],
            "principal_id": grant["principal_id"],
            "principal_name": (
                users.get(grant["principal_id"])
                if grant["principal_type"] == "user"
                else groups.get(grant["principal_id"])
            ) or "unknown",
            "atom": grant["atom"],
            "granted_by": grant["granted_by"],
            "created_at": grant["created_at"],
        }
        for grant in grants
    ]
    return {"items": items}

@app.post("/api/uploads/repositories/grants", status_code=201)
def set_repo_grants_route(repo_id: str, payload: SetRepoGrantsRequest, request: Request, user: CurrentUser) -> dict:
    repo = database.get_owned_repository(validate_repo_id(repo_id))
    if not repo:
        raise HTTPException(status_code=404, detail="Local model not found.")
    _require_repo_manager(user, repo)
    atoms = sorted(set(payload.atoms))
    unknown = sorted(set(atoms) - REPO_ATOMS)
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown atom(s): {', '.join(unknown)}.")
    with database.connect() as connection:
        if payload.principal_type == "user":
            exists = connection.execute(
                "SELECT id FROM users WHERE id = ?", (payload.principal_id,)
            ).fetchone()
        else:
            exists = connection.execute(
                "SELECT id FROM groups WHERE id = ?", (payload.principal_id,)
            ).fetchone()
    if not exists:
        raise HTTPException(status_code=404, detail="Principal not found.")
    inserted = database.grant_repo_atoms(
        repo["repo_id"],
        payload.principal_type,
        payload.principal_id,
        atoms,
        user["id"],
        utc_iso(),
    )
    audit.audit_user_action(
        database, settings, request, user,
        "grant:repo",
        "allow",
        f"granted {', '.join(atoms)} to {payload.principal_type}:{payload.principal_id}",
    )
    return {"added": inserted}

@app.delete("/api/uploads/repositories/grants")
def revoke_repo_grant_route(
    repo_id: str,
    principal_type: str,
    principal_id: str,
    atom: str,
    request: Request,
    user: CurrentUser,
) -> dict:
    repo = database.get_owned_repository(validate_repo_id(repo_id))
    if not repo:
        raise HTTPException(status_code=404, detail="Local model not found.")
    _require_repo_manager(user, repo)
    if principal_type not in ("user", "group"):
        raise HTTPException(status_code=400, detail="Principal type must be user or group.")
    if atom not in REPO_ATOMS:
        raise HTTPException(status_code=400, detail="Unknown atom.")
    if not database.revoke_repo_grant(repo["repo_id"], principal_type, principal_id, atom):
        raise HTTPException(status_code=404, detail="Grant not found.")
    audit.audit_user_action(
        database, settings, request, user,
        "grant:repo",
        "allow",
        f"revoked {atom} from {principal_type}:{principal_id}",
    )
    return {"status": "revoked"}


@app.get("/api/admin/status")
def server_status(_: SettingsAdmin) -> dict:
    """Effective, non-secret configuration for the read-only server panels."""
    providers = []
    for name in (settings.hub_providers or "hf,modelscope").split(","):
        spec = provider_spec(name.strip().lower())
        if spec and spec.display_name not in providers:
            providers.append(spec.display_name)
    with database.connect() as connection:
        connection.execute("SELECT 1").fetchone()
    return {
        "database_connected": True,
        "hub": {"enabled": settings.hub_enabled, "providers": providers},
        "audit": {
            "enabled": settings.audit_log_enabled,
            "retention_days": settings.audit_retention_days,
            "stdout": settings.audit_log_enabled and settings.audit_log_stdout,
        },
        "downloads": {
            "concurrent": settings.max_concurrent_downloads,
            "workers": settings.download_workers_per_job,
            "attempts": settings.download_max_attempts,
            "retry_seconds": settings.download_retry_seconds,
            "xet": settings.enable_xet,
        },
        "auth": {
            "secure_cookies": settings.cookies_secure,
            "session_hours": settings.session_ttl_hours,
            "origin_check": settings.origin_check,
        },
    }


@app.get("/api/admin/audit-events")
def list_audit_events_route(_: AuditRead, limit: Annotated[int, Query(ge=1, le=200)] = 100) -> dict:
    with database.connect() as connection:
        rows = connection.execute(
            """
            SELECT seq, occurred_at, principal_kind, principal_id, action,
                   resource, outcome, reason, client_ip, request_id
            FROM audit_events
            ORDER BY seq DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return {"items": [dict(row) for row in rows]}

@app.get("/api/me/atoms")
def me_atoms(user: CurrentUser) -> dict:
    direct = set(atoms_for_role(user["role"])) if is_valid_role(user["role"]) else set()
    from_groups = database.effective_atoms_for_user(user["id"])
    groups = []
    with database.connect() as connection:
        rows = connection.execute(
            """
            SELECT g.id, g.name FROM groups g
            JOIN group_membership m ON m.group_id = g.id
            WHERE m.user_id = ?
            ORDER BY LOWER(g.name)
            """,
            (user["id"],),
        ).fetchall()
    groups = [dict(row) for row in rows]
    return {
        "role": user["role"],
        "atoms": sorted(direct | set(from_groups)),
        "groups": groups,
    }

@app.get("/api/admin/groups")
def list_groups_route(_: UsersAdmin) -> dict:
    member_names: dict[str, str] = {}
    with database.connect() as connection:
        rows = connection.execute("SELECT id, username, display_name FROM users").fetchall()
    member_names = {row["id"]: row["username"] for row in rows}
    groups = []
    for group in database.list_groups():
        payload = _group_payload(group)
        payload["members"] = [
            {"id": member_id, "username": member_names.get(member_id, "unknown")}
            for member_id in group["member_ids"]
        ]
        groups.append(payload)
    return {"items": groups}

@app.post("/api/admin/groups", status_code=201)
def create_group_route(payload: CreateGroupRequest, request: Request, user: UsersAdmin) -> dict:
    import uuid as _uuid

    atoms = _validate_atoms(payload.atoms)
    name = _validate_group_name(payload.name)
    timestamp = utc_iso()
    try:
        group = database.create_group(
            {
                "id": _uuid.uuid4().hex,
                "name": name,
                "description": payload.description.strip(),
                "origin": "local",
                "external_key": None,
                "created_at": timestamp,
                "updated_at": timestamp,
                "atoms": atoms,
            }
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except INTEGRITY_ERRORS as error:
        raise HTTPException(status_code=409, detail="That group name is already in use.") from error
    _audit_group(database, settings, request, user, "group:create", "allow", f"created {name}")
    return _group_payload(group)

@app.patch("/api/admin/groups/{group_id}")
def update_group_route(group_id: str, payload: UpdateGroupRequest, request: Request, user: UsersAdmin) -> dict:
    atoms = _validate_atoms(payload.atoms)
    name = _validate_group_name(payload.name)
    try:
        group = database.update_group(
            group_id,
            name=name,
            description=payload.description.strip(),
            atoms=atoms,
            updated_at=utc_iso(),
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except INTEGRITY_ERRORS as error:
        raise HTTPException(status_code=409, detail="That group name is already in use.") from error
    if group is None:
        raise HTTPException(status_code=404, detail="Group not found.")
    _audit_group(database, settings, request, user, "group:update", "allow", f"updated {name}")
    return _group_payload(group)

@app.delete("/api/admin/groups/{group_id}")
def delete_group_route(group_id: str, request: Request, user: UsersAdmin) -> dict:
    group = database.get_group(group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Group not found.")
    database.delete_group(group_id)
    _audit_group(database, settings, request, user, "group:delete", "allow", f"deleted {group['name']}")
    return {"status": "deleted"}

@app.post("/api/admin/groups/{group_id}/members", status_code=201)
def add_group_member_route(group_id: str, payload: AddGroupMemberRequest, request: Request, user: UsersAdmin) -> dict:
    group = database.get_group(group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Group not found.")
    if group["origin"] == "idp":
        raise HTTPException(
            status_code=409,
            detail="Membership of this group is managed by the identity provider.",
        )
    try:
        database.add_group_member(group_id, payload.user_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="User not found.") from error
    _audit_group(database, settings, request, user, "group:member", "allow", f"added to {group['name']}")
    return {"status": "added"}

@app.delete("/api/admin/groups/{group_id}/members/{user_id}")
def remove_group_member_route(group_id: str, user_id: str, request: Request, user: UsersAdmin) -> dict:
    group = database.get_group(group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Group not found.")
    if group["origin"] == "idp":
        raise HTTPException(
            status_code=409,
            detail="Membership of this group is managed by the identity provider.",
        )
    if not database.remove_group_member(group_id, user_id):
        raise HTTPException(status_code=404, detail="Membership not found.")
    _audit_group(database, settings, request, user, "group:member", "allow", f"removed from {group['name']}")
    return {"status": "removed"}

@app.post("/api/mcp")
async def mcp_endpoint(request: Request, user: McpCaller) -> Response:
    """Streamable-HTTP MCP endpoint: one JSON-RPC message per POST,
    answered with a single JSON response. Stateless; no SSE."""
    raw = await request.body()
    return await run_in_threadpool(_dispatch_mcp, request, user, raw)


def _dispatch_mcp(request: Request, user: dict[str, Any], raw: bytes) -> Response:
    """Keep synchronous permission checks, tool execution and audit I/O off the event loop."""
    try:
        payload = json.loads(raw or b"null")
    except (ValueError, UnicodeDecodeError):
        return JSONResponse(parse_error_response(), status_code=400)
    if payload is None:
        return JSONResponse(parse_error_response(), status_code=400)
    services = mcp_services()
    key = getattr(request.state, "agent_key", None)
    if key is None:
        actor = principal_for_user(user, database.effective_atoms_for_user(user["id"]))
        services.session_permissions = actor.atoms
        scopes = set()
    else:
        actor = principal_for_key(key, user)
        scopes = set(key.get("scopes") or [])
    status, response = handle_mcp_message(payload, user, scopes, services)
    if services.tool:
        request.state.tool = services.tool
        request.state.tool_outcome = services.tool_outcome
        audit.audit_event(
            database, settings,
            principal_kind=actor.kind, principal_id=actor.id,
            action=f"mcp:{services.tool}", resource=services.tool_resource,
            outcome="deny" if services.tool_outcome == "denied" else "allow",
            reason=services.tool_reason,
            client_ip=request.state.client_ip, request_id=request.state.request_id,
        )
    if response is None:
        return Response(status_code=202)
    return JSONResponse(response, status_code=status)

@app.delete("/api/mcp")
def mcp_session_end(_: McpCaller) -> Response:
    """Stateless endpoint: sessions end by simply stopping."""
    return Response(status_code=204)

@app.get("/api/mcp")
def mcp_stream(_: McpCaller) -> Response:
    """No server-push stream in this deployment."""
    raise HTTPException(status_code=405, detail="Server-sent events are not offered; use POST.")

class WatchRequest(BaseModel):
    repo_id: str
    source: str | None = None

    @field_validator("repo_id")
    @classmethod
    def watch_repo_is_valid(cls, value: str) -> str:
        return validate_repo_id(value)

@app.get("/api/watches")
def list_watches(user: CurrentUser) -> dict:
    """The watcher's subscriptions, shaped from stored facts only."""
    items = []
    for row in database.list_watched_models(user["id"]):
        copy = database.get_local_model(
            row["repo_id"], source=row.get("source") or "huggingface"
        )
        items.append(build_watch_payload(row, copy))
    previews = database.note_previews(user["id"], user["role"] == "admin")
    for item in items:
        key = f"{item.get('source') or 'huggingface'}:{item['repo_id']}"
        if key in previews:
            item["note_preview"] = previews[key]
    return {
        "items": items,
        "count": len(items),
        "stale_count": sum(item["update_available"] for item in items),
    }

@app.post("/api/watches/check")
def check_watches_now(user: ModelsDownload) -> dict:
    """Immediate upstream checks for the caller's watches."""
    import time

    rows = database.list_watched_models(user["id"])
    checked = 0
    unreachable = 0
    for row in rows:
        if watch_poller.check_one(row, utc_iso()):
            checked += 1
        else:
            unreachable += 1
        time.sleep(1.0)
    return {"checked": checked, "unreachable": unreachable}


@app.post("/api/watches", status_code=201)
def watch_model(payload: WatchRequest, user: ModelsDownload) -> dict:
    try:
        row = watch_ensure_for_user(payload.repo_id, user["id"], source=payload.source)
    except WatchError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    copy = database.get_local_model(
        payload.repo_id, source=row.get("source") or "huggingface"
    )
    return build_watch_payload(row, copy)

@app.delete("/api/watches/{repo_id:path}")
def unwatch_model(
    repo_id: str,
    user: ModelsDownload,
    source: Annotated[str, Query(max_length=32)] = "",
) -> dict:
    try:
        validated = validate_repo_id(repo_id)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    rows = database.find_watched_models(user["id"], validated)
    if source:
        rows = [row for row in rows if row["source"] == source]
    if not rows:
        raise HTTPException(status_code=404, detail="This model is not being watched.")
    if len(rows) > 1:
        names = ", ".join(sorted(row["source"] for row in rows))
        raise HTTPException(
            status_code=409,
            detail=(
                f"This repository is watched from more than one source ({names}); "
                "specify which watch you mean with a source."
            ),
        )
    if not database.delete_watched_model(user["id"], validated, source=rows[0]["source"]):
        raise HTTPException(status_code=404, detail="This model is not being watched.")
    return {"status": "unwatched"}

@app.post("/api/watches/{repo_id:path}/seen")
def mark_watch_seen(
    repo_id: str,
    user: SessionWrite,
    source: Annotated[str, Query(max_length=32)] = "",
) -> dict:
    try:
        validated = validate_repo_id(repo_id)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    rows = database.find_watched_models(user["id"], validated)
    if source:
        rows = [row for row in rows if row["source"] == source]
    if not rows:
        raise HTTPException(status_code=404, detail="This model is not being watched.")
    if len(rows) > 1:
        names = ", ".join(sorted(row["source"] for row in rows))
        raise HTTPException(
            status_code=409,
            detail=(
                f"This repository is watched from more than one source ({names}); "
                "specify which watch you mean with a source."
            ),
        )
    row = rows[0]
    upstream = str(row.get("upstream_sha") or "").strip()
    if not upstream:
        raise HTTPException(
            status_code=409,
            detail="Nothing to acknowledge: no upstream change has been recorded.",
        )
    row = database.mark_watch_seen(
        user["id"], validated, upstream, utc_iso(), source=row["source"]
    )
    copy = database.get_local_model(validated, source=row["source"])
    return build_watch_payload(row, copy)

@app.post("/api/local-models/scan")
async def scan_local_models(_: LibraryScan) -> dict:
    return await run_in_threadpool(refresh_model_index)

REPO_ATOMS = frozenset({"repo:read", "repo:download", "repo:admin", "repo:delete"})

def _upload_grant_principal(user: dict[str, Any], model: dict[str, Any]):
    repo = database.get_owned_repository(model["repo_id"])
    owner = repo.get("owner_id") if repo else None
    extra = set(database.repo_grant_atoms(model["repo_id"], user["id"]))
    if owner and user["id"] == owner:
        extra |= REPO_ATOMS
    org_atoms = {
        atom for atom in database.effective_atoms_for_user(user["id"])
        if not is_repo_atom(atom)
    }
    principal = principal_for_user(user, frozenset(org_atoms | extra))
    return principal

def _upload_allowed(user: dict[str, Any], model: dict[str, Any], atom: str) -> bool:
    return authorize(
        _upload_grant_principal(user, model),
        atom,
        database=database,
        settings=settings,
        resource=model["repo_id"],
        acting_user=user,
    )


def _require_upload_atom(user: dict[str, Any], model: dict[str, Any] | None, atom: str) -> None:
    if model and model.get("source") == "user-upload" and not _upload_allowed(user, model, atom):
        raise HTTPException(status_code=404, detail="Local model not found.")

def _require_upload_read(user: dict[str, Any], model: dict[str, Any] | None) -> None:
    if not model or model.get("source") != "user-upload":
        return
    if not _upload_allowed(user, model, "repo:read"):
        raise HTTPException(status_code=404, detail="Local model not found")

def visible_model(
    repo_id: str, user: dict[str, Any], source: str | None = None
) -> dict[str, Any]:
    try:
        validated = validate_repo_id(repo_id)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if source is not None:
        model = database.get_visible_local_model(user["id"], validated, source=source)
        if not model:
            raise HTTPException(status_code=404, detail="Local model not found")
        _require_upload_read(user, model)
        return model
    rows = database.find_visible_local_models(user["id"], validated)
    if not rows:
        raise HTTPException(status_code=404, detail="Local model not found")
    if len(rows) > 1:
        names = ", ".join(sorted(row["source"] for row in rows))
        raise HTTPException(
            status_code=409,
            detail=(
                f"This repository is stored from more than one source ({names}); "
                "specify which copy you mean with a source."
            ),
        )
    _require_upload_read(user, rows[0])
    return rows[0]

@app.post("/api/local-models/{repo_id:path}/restore")
async def restore_local_model(repo_id: str, user: ModelsDownload, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    _require_upload_atom(user, model, "repo:delete")
    if model["storage_backend"] != "s3":
        raise HTTPException(status_code=409, detail="This model is not backed by S3.")
    if database.find_active_download(model["repo_id"], source=model["source"]):
        raise HTTPException(
            status_code=409,
            detail="Wait for the active download to finish before restoring this cache.",
        )
    try:
        root = await run_in_threadpool(
            model_storage.restore_repository, model["repo_id"], source=model["source"]
        )
        await run_in_threadpool(indexer.index_path, root)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    result = indexer.files_for_model(model["repo_id"], source=model["source"])
    if not result:
        raise HTTPException(status_code=404, detail="Local model not found")
    result["siblings"] = [
        {"source": copy["source"], "size_bytes": copy["size_bytes"], "sha": copy.get("sha")}
        for copy in database.find_local_models(model["repo_id"])
        if copy["source"] != model["source"]
    ]
    return result

@app.delete("/api/local-models/{repo_id:path}/cache")
async def evict_local_model_cache(repo_id: str, user: LibraryDelete, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    if model["storage_backend"] != "s3":
        raise HTTPException(status_code=409, detail="Only S3-backed models have a removable cache.")
    if database.find_active_download(model["repo_id"], source=model["source"]):
        raise HTTPException(
            status_code=409,
            detail="Wait for the active download to finish before removing this cache.",
        )
    try:
        await run_in_threadpool(
            model_storage.evict_repository_cache, model["repo_id"], source=model["source"]
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    updated = database.set_local_model_cached(model["repo_id"], False, source=model["source"])
    return {"status": "evicted", "model": updated}

# Model notes: per-model threads, private to the author by default.
# Mutations belong to author. Admin sees every thread but cannot edit
# another's entries. Agents act as their owner and have access to their
# owner's notes.

class NoteCreateRequest(BaseModel):
    body: str = Field(min_length=1, max_length=8000)
    pinned: bool = False

class NoteEditRequest(BaseModel):
    body: str = Field(min_length=1, max_length=8000)

class NotePinRequest(BaseModel):
    pinned: bool

class NoteShareRequest(BaseModel):
    shared: bool

def own_note(note_id: str, model: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    note = database.get_model_note(note_id)
    if not note or (note["source"], note["repo_id"]) != (model["source"], model["repo_id"]):
        raise HTTPException(status_code=404, detail="Note not found.")
    if note["author_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only the author may change this note.")
    return note

@app.get("/api/local-models/{repo_id:path}/notes")
def list_model_notes_route(repo_id: str, user: ModelsRead, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    items = database.list_model_notes(
        model["repo_id"], user["id"], user["role"] == "admin", source=model["source"]
    )
    return {"items": items, "count": len(items)}

@app.post("/api/local-models/{repo_id:path}/notes", status_code=201)
def create_model_note_route(
    repo_id: str, payload: NoteCreateRequest, user: NotesWrite, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    timestamp = utc_iso()
    note = database.create_model_note(
        {
            "id": uuid.uuid4().hex,
            "repo_id": model["repo_id"],
            "source": model["source"],
            "author_id": user["id"],
            "body": payload.body.strip(),
            "pinned": 0,
            "shared": 0,
            "created_at": timestamp,
            "updated_at": timestamp,
        }
    )
    if payload.pinned:
        note = database.set_model_note_pinned(note["id"], True, utc_iso())
    return note

@app.patch("/api/local-models/{repo_id:path}/notes/{note_id}")
def edit_model_note_route(
    repo_id: str, note_id: str, payload: NoteEditRequest, user: NotesWrite, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    own_note(note_id, model, user)
    return database.update_model_note(
        note_id, body=payload.body.strip(), updated_at=utc_iso()
    )

@app.post("/api/local-models/{repo_id:path}/notes/{note_id}/pin")
def pin_model_note_route(
    repo_id: str, note_id: str, payload: NotePinRequest, user: NotesWrite, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    own_note(note_id, model, user)
    updated = database.set_model_note_pinned(note_id, payload.pinned, utc_iso())
    if not updated:
        raise HTTPException(status_code=404, detail="Note not found.")
    return updated

@app.post("/api/local-models/{repo_id:path}/notes/{note_id}/share")
def share_model_note_route(
    repo_id: str, note_id: str, payload: NoteShareRequest, user: NotesWrite, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    own_note(note_id, model, user)
    updated = database.set_model_note_shared(note_id, payload.shared, utc_iso())
    if not updated:
        raise HTTPException(status_code=404, detail="Note not found.")
    thread = database.list_model_notes(
        model["repo_id"], user["id"], user["role"] == "admin", source=model["source"]
    )
    # Same listing contract as the notes GET route; a bare list here
    # failed response validation and made every share a 500.
    return {"items": thread, "count": len(thread)}

@app.delete("/api/local-models/{repo_id:path}/notes/{note_id}")
def delete_model_note_route(repo_id: str, note_id: str, user: NotesWrite, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    own_note(note_id, model, user)
    database.delete_model_note(note_id)
    return {"status": "deleted"}

class UpdateApplyRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)

class FileDeletionRequest(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=200)

class CopyDeletionRequest(BaseModel):
    confirmation: str = Field(min_length=1, max_length=300)

class MoveRequest(BaseModel):
    destination: str = Field(min_length=1, max_length=40)

def tracked_model_root(model: dict[str, Any]) -> Path:
    return model_root(model)

def require_no_active_download(model: dict[str, Any], action: str) -> None:
    if database.find_active_download(model["repo_id"], source=model["source"]):
        raise HTTPException(
            status_code=409,
            detail=f"Wait for the active download to finish before {action}.",
        )

@app.get("/api/local-models/{repo_id:path}/deletion")
def local_model_deletion_plan(repo_id: str, user: ModelsRead, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    return build_deletion_proposal(model["repo_id"], tracked_model_root(model))

@app.post("/api/local-models/{repo_id:path}/deletion/files")
def apply_local_model_file_deletion(
    repo_id: str, request: FileDeletionRequest, user: LibraryDelete, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    _require_upload_atom(user, model, "repo:delete")
    require_no_active_download(model, "deleting files")
    try:
        summary = delete_selected_files(
            model["repo_id"],
            tracked_model_root(model),
            request.paths,
            storage_backend=model["storage_backend"],
        )
    except DeletionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    indexer.index_path(tracked_model_root(model))
    model_storage.sync_repository(model["repo_id"], tracked_model_root(model), source=model["source"])
    return summary

@app.delete("/api/local-models/{repo_id:path}")
async def delete_local_model_copy(
    repo_id: str, request: CopyDeletionRequest, user: LibraryDelete, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    _require_upload_atom(user, model, "repo:delete")
    require_no_active_download(model, "deleting this model")
    try:
        await run_in_threadpool(
            delete_whole_copy,
            model["repo_id"],
            tracked_model_root(model),
            request.confirmation,
            model_storage=model_storage,
            source=model["source"],
            storage_root=settings.model_storage,
        )
    except DeletionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    database.delete_local_model(model["repo_id"], source=model["source"])
    return {"status": "deleted"}

def require_location(name: str) -> StorageLocation:
    location = find_location(locations, name)
    if not location:
        raise HTTPException(status_code=404, detail=f"Unknown storage location '{name}'.")
    return location

@app.post("/api/local-models/{repo_id:path}/moves", status_code=202)
async def move_local_model(repo_id: str, request: MoveRequest, user: LibraryMove, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    _require_upload_atom(user, model, "repo:admin")
    if model["storage_backend"] != "filesystem":
        raise HTTPException(
            status_code=409,
            detail="S3-backed copies are moved by restoring or evicting the local cache instead.",
        )
    require_no_active_download(model, "moving this model")
    source = require_location(str(model.get("location") or primary_location_name))
    destination = require_location(request.destination)
    plan = await run_in_threadpool(
        _build_move_plan_checked,
        model["repo_id"],
        source,
        destination,
        model["relative_path"],
    )
    try:
        result = await run_in_threadpool(
            apply_move,
            plan,
            source,
            destination,
            indexer=indexer,
        )
    except MoveError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "moved", **result}

def _build_move_plan_checked(
    repo_id: str,
    source: StorageLocation,
    destination: StorageLocation,
    relative_path: str,
) -> dict[str, Any]:
    free_bytes: int | None = None
    try:
        free_bytes = shutil.disk_usage(destination.root).free
    except OSError:
        free_bytes = None
    try:
        return build_move_plan(
            repo_id,
            source,
            destination,
            relative_path,
            destination_free_bytes=free_bytes,
        )
    except MoveError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

def tracked_update_diff(model: dict[str, Any], root: Path) -> dict[str, Any]:
    """Compute the update diff artifact for a library copy (or raise)."""
    model_source = model.get("source") or "huggingface"
    if model_source == "user-upload":
        raise HTTPException(
            status_code=409,
            detail="Uploaded repositories have no upstream to diff against; re-upload the repository to refresh it.",
        )
    try:
        sources.resolve(model_source)
    except SourceConfigError:
        raise HTTPException(
            status_code=409,
            detail=f"Update diffs from source '{model_source}' are not available: the source is disabled.",
        ) from None
    manifest = read_manifest(root)
    revision = sources.resolve(model_source).capabilities.default_revision
    try:
        details = hub.model_details(model["repo_id"], revision, source=model_source)
    except Exception as error:
        raise HTTPException(
            status_code=502, detail=f"Upstream lookup failed: {error}"
        ) from error
    try:
        return build_update_diff(manifest, details, root=root)
    except UpdateDiffError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

@app.get("/api/local-models/{repo_id:path}/verify")
def verify_local_model(repo_id: str, user: ModelsRead, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    root = tracked_model_root(model)
    try:
        return verify_copy(root)
    except VerifyError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

@app.get("/api/local-models/{repo_id:path}/updates")
async def local_model_updates(repo_id: str, user: ModelsRead, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    if database.find_active_download(model["repo_id"], source=model["source"]):
        raise HTTPException(
            status_code=409,
            detail="Wait for the active download to finish before checking for updates.",
        )
    return await run_in_threadpool(tracked_update_diff, model, tracked_model_root(model))

@app.post("/api/local-models/{repo_id:path}/updates/apply", status_code=202)
async def apply_local_model_updates(
    repo_id: str, request: UpdateApplyRequest, user: ModelsDownload, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    if database.find_active_download(model["repo_id"], source=model["source"]):
        raise HTTPException(
            status_code=409,
            detail="Wait for the active download to finish before updating this model.",
        )
    diff = await run_in_threadpool(tracked_update_diff, model, tracked_model_root(model))
    try:
        paths = apply_paths(diff, request.paths)
    except UpdateApplyError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if not paths:
        raise HTTPException(
            status_code=409,
            detail="Nothing to update: this copy already matches the upstream revision.",
        )
    try:
        return downloads.queue(
            model["repo_id"],
            diff["upstream"]["sha"],
            mode="custom",
            user_id=user["id"],
            custom_include=exact_patterns(paths),
            update_merge=True,
            source=model["source"],
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

@app.get("/api/local-models/{repo_id:path}/card")
async def local_model_card(repo_id: str, user: ModelsRead, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    """The card is pinned to this copy's on-disk sha: nothing refetches
    while the copy hasn't moved, and an unreachable upstream yields no
    card — absent beats stale.
    """
    model = visible_model(repo_id, user, source=source or None)
    validated = model["repo_id"]
    copy = database.get_local_model(validated, source=model["source"])
    sha = (copy or {}).get("sha") or None
    if sha:
        snapshot = database.get_card_snapshot(
            validated, sha, source=model["source"]
        )
        if snapshot:
            return {
                "sha": sha,
                "card": snapshot["card_text"],
                "fetched_at": snapshot["fetched_at"],
            }
        try:
            card = await run_in_threadpool(hub.read_model_card, validated, sha, source=model["source"])
        except Exception:
            card = None
        fetched_at = None
        if card:
            fetched_at = utc_iso()
            database.store_card_snapshot(
                {
                    "source": model["source"],
                    "repo_id": validated,
                    "sha": sha,
                    "card_text": card,
                    "fetched_at": fetched_at,
                }
            )
        return {"sha": sha, "card": card, "fetched_at": fetched_at}
    return {"sha": None, "card": None, "fetched_at": None}

@app.get("/api/local-models/{repo_id:path}")
def local_model(repo_id: str, user: ModelsRead, source: Annotated[str, Query(max_length=32)] = "",) -> dict:
    model = visible_model(repo_id, user, source=source or None)
    root = model_root(model)
    if model["storage_backend"] == "s3" and (not model["cached"] or not root.is_dir()):
        database.set_local_model_cached(model["repo_id"], False, source=model["source"])
        remote = model_storage.list_repository_files(model["repo_id"], source=model["source"])
        if not remote:
            raise HTTPException(status_code=404, detail="S3 model files were not found.")
        remote["model"] = database.get_local_model(
            model["repo_id"], source=model["source"]
        )
        return remote
    result = indexer.files_for_model(model["repo_id"], source=model["source"])
    if not result:
        raise HTTPException(status_code=404, detail="Local model not found")
    result["siblings"] = [
        {"source": copy["source"], "size_bytes": copy["size_bytes"], "sha": copy.get("sha")}
        for copy in database.find_local_models(model["repo_id"])
        if copy["source"] != model["source"]
    ]
    return result

# Per-user preferences: the preferences model lives in database.py.

class PreferencesUpdateRequest(BaseModel):
    preferences: dict[str, Any]

@app.get("/api/preferences")
def read_preferences(user: CurrentUser) -> dict:
    return {"preferences": database.get_user_preferences(user["id"])}

@app.put("/api/preferences")
def write_preferences(payload: PreferencesUpdateRequest, user: SessionWrite) -> dict:
    try:
        stored = database.set_user_preferences(user["id"], payload.preferences, utc_iso())
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return {"preferences": stored}

@app.get("/api/collections")
def list_collections(user: CurrentUser) -> dict:
    return {"items": database.list_collections(user["id"])}

@app.post("/api/collections", status_code=201)
def create_collection(payload: CollectionRequest, user: SessionWrite) -> dict:
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Collection name is required.")
    timestamp = utc_iso()
    try:
        return database.create_collection(
            {
                "id": uuid.uuid4().hex,
                "user_id": user["id"],
                "name": name,
                "description": payload.description.strip(),
                "created_at": timestamp,
                "updated_at": timestamp,
            }
        )
    except INTEGRITY_ERRORS as error:
        raise HTTPException(
            status_code=409, detail="You already have a collection with that name."
        ) from error

@app.delete("/api/collections/{collection_id}")
def delete_collection(collection_id: str, user: SessionWrite) -> dict:
    if not database.delete_collection(collection_id, user["id"]):
        raise HTTPException(status_code=404, detail="Collection not found.")
    return {"status": "deleted"}

def safe_saved_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "author",
        "pipeline_tag",
        "library_name",
        "license",
        "parameter_count",
        "last_modified",
        "local",
    }
    result = {key: value for key, value in metadata.items() if key in allowed}
    if len(json.dumps(result)) > 16_000:
        raise ValueError("Saved model metadata is too large.")
    return result

@app.get("/api/saved-models")
def list_saved_models(
    user: CurrentUser,
    query: Annotated[str, Query(max_length=200)] = "",
    collection_id: Annotated[str, Query(max_length=100)] = "",
) -> dict:
    items = database.list_saved_models(user["id"], query, collection_id)
    return {"items": items, "count": len(items)}

@app.post("/api/saved-models")
def save_model(payload: SavedModelRequest, user: SessionWrite) -> dict:
    timestamp = utc_iso()
    source = payload.source or "huggingface"
    existing = database.get_saved_model(user["id"], payload.repo_id, source=source)
    try:
        return database.save_model(
            {
                "id": existing["id"] if existing else uuid.uuid4().hex,
                "user_id": user["id"],
                "repo_id": payload.repo_id,
                "source": source,
                "note": payload.note.strip(),
                "metadata_json": json.dumps(safe_saved_metadata(payload.metadata)),
                "created_at": existing["created_at"] if existing else timestamp,
                "updated_at": timestamp,
            },
            payload.collection_ids,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

@app.delete("/api/saved-models/{repo_id:path}")
def unsave_model(
    repo_id: str,
    user: SessionWrite,
    source: Annotated[str, Query(max_length=32)] = "huggingface",
) -> dict:
    try:
        validated = validate_repo_id(repo_id)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if not database.delete_saved_model(user["id"], validated, source=source):
        raise HTTPException(status_code=404, detail="Saved model not found.")
    return {"status": "removed"}

@app.get("/api/uploads/repositories")
def list_upload_repositories(user: CurrentUser) -> dict:
    return {"items": database.list_owned_repositories(user["id"])}

@app.post("/api/uploads/repositories", status_code=201)
def create_upload_repository(payload: RepositoryRequest, user: UploadsCreate) -> dict:
    try:
        return uploads.create_repository(
            user, payload.slug, payload.description, payload.visibility
        )
    except (ValueError, FileExistsError, *INTEGRITY_ERRORS) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

@app.patch("/api/uploads/repositories")
def update_upload_repository(
    payload: RepositoryUpdateRequest,
    user: UploadsManage,
    repo_id: Annotated[str, Query(max_length=200)],
) -> dict:
    repo = database.get_owned_repository(validate_repo_id(repo_id))
    if repo is None:
        raise HTTPException(status_code=404, detail="Repository not found.")
    if repo["owner_id"] != user["id"]:
        _require_repo_manager(user, repo, "repo:admin")
    try:
        return uploads.update_repository(
            validate_repo_id(repo_id),
            repo["owner_id"],
            payload.description,
            payload.visibility,
        )
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

@app.get("/api/uploads/repositories/files/status")
def upload_file_status(
    user: CurrentUser,
    repo_id: Annotated[str, Query(max_length=200)],
    path: Annotated[str, Query(max_length=500)],
) -> dict:
    try:
        return uploads.file_status(repo_id, user["id"], path)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

@app.put("/api/uploads/repositories/files")
async def upload_file_chunk(
    request: Request,
    user: UploadsCreate,
    repo_id: Annotated[str, Query(max_length=200)],
    path: Annotated[str, Query(max_length=500)],
) -> dict:
    try:
        offset = int(request.headers.get("Upload-Offset", "-1"))
        total = int(request.headers.get("Upload-Length", "-1"))
    except ValueError as error:
        raise HTTPException(status_code=400, detail="Upload headers are invalid.") from error
    try:
        content_length = int(request.headers.get("Content-Length", "0") or 0)
    except ValueError as error:
        raise HTTPException(status_code=400, detail="Content length is invalid.") from error
    if content_length > settings.upload_chunk_mb * 1024**2:
        raise HTTPException(status_code=413, detail="Upload chunk is too large.")
    chunks: list[bytes] = []
    received = 0
    limit = settings.upload_chunk_mb * 1024**2
    async for chunk in request.stream():
        received += len(chunk)
        if received > limit:
            raise HTTPException(status_code=413, detail="Upload chunk is too large.")
        chunks.append(chunk)
    payload = b"".join(chunks)
    try:
        return await run_in_threadpool(
            uploads.upload_chunk,
            repo_id,
            user["id"],
            path,
            offset,
            total,
            payload,
        )
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except FileExistsError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (ValueError, OSError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

@app.post("/api/uploads/repositories/finalize")
async def finalize_upload_repository(
    user: UploadsCreate, repo_id: Annotated[str, Query(max_length=200)]
) -> dict:
    try:
        return await run_in_threadpool(uploads.finalize, repo_id, user["id"])
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

@app.delete("/api/uploads/repositories")
async def delete_upload_repository(
    payload: DeleteRepositoryRequest,
    user: UploadsManage,
    repo_id: Annotated[str, Query(max_length=200)],
) -> dict:
    repo = database.get_owned_repository(validate_repo_id(repo_id))
    if repo is None:
        raise HTTPException(status_code=404, detail="Repository not found.")
    if repo["owner_id"] != user["id"]:
        _require_repo_manager(user, repo, "repo:delete")
    try:
        await run_in_threadpool(
            uploads.delete_repository, repo_id, repo["owner_id"], payload.confirmation
        )
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "deleted"}

from .hub_api import create_hub_router

app.include_router(
    create_hub_router(
        database=database,
        get_settings=lambda: settings,
        auth_service=auth,
        sources=sources,
        indexer=indexer,
        model_storage=model_storage,
        locations=list(locations),
    )
)

app_directory = Path(__file__).resolve().parent
static_directory = next(
    (
        candidate
        for candidate in (
            app_directory.parent / "static",
            app_directory.parent.parent / "frontend" / "dist",
        )
        if (candidate / "index.html").is_file()
    ),
    None,
)
if static_directory is not None:
    app.mount("/", StaticFiles(directory=static_directory, html=True), name="frontend")
