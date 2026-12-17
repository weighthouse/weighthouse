"""The provider-agnostic underbelly of the served hub surface.

Each provider ships a downstream adapter (providers/downstream_hf.py,
providers/downstream_ms.py). This module is what adapters share: the
context they work through (storage scans, visibility, bytes) and the
small pieces of HTTP that are identical for every provider.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from ..audit import audit_event
from ..authz import authorize
from ..config import validate_repo_id
from ..locations import find_location
from ..rbac import principal_for_user
from ..agentkeys import AgentOwner

logger = logging.getLogger("hub")

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_USER_UPLOAD = "user-upload"
_DOTFILE_PARTS = {".cache"}

_CONTENT_TYPES = {
    ".json": "application/json",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".safetensors": "application/octet-stream",
    ".gguf": "application/octet-stream",
    ".bin": "application/octet-stream",
    ".pt": "application/octet-stream",
    ".onnx": "application/octet-stream",
}


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _content_type(path: str) -> str:
    suffix = Path(path).suffix.lower()
    return _CONTENT_TYPES.get(suffix, "application/octet-stream")


def _atom_dep(api: "HubApi", atom: str):
    from fastapi import Depends

    def _dep(request: Request):
        return api.authenticate(request, atom)

    _dep.atom = atom
    return Depends(_dep)


class HubApi:
    """Everything an adapter needs to serve its surface."""

    def __init__(self, *, database: Any, get_settings, auth_service: Any, indexer: Any, model_storage: Any, locations: list[Any]):
        self.database = database
        self.get_settings = get_settings
        self.auth_service = auth_service
        self.indexer = indexer
        self.model_storage = model_storage
        self.locations = locations
        self.read = _atom_dep(self, "hub:read")
        self.pull = _atom_dep(self, "hub:pull")

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------
    def enabled(self) -> bool:
        return bool(getattr(self.get_settings(), "hub_enabled", False))

    def providers(self) -> list[str]:
        raw = getattr(self.get_settings(), "hub_providers", "hf,modelscope") or "hf,modelscope"
        return [item.strip().lower() for item in raw.split(",") if item.strip()]

    def _client_ip(self, request: Request):
        client = request.client
        return client.host if client else None

    def _request_id(self, request: Request) -> str:
        return getattr(request.state, "request_id", "")

    def _session_principal(self, request: Request):
        token = request.cookies.get(self.auth_service.cookie_name)
        session = self.auth_service.session(token) if token else None
        user = session.get("user") if session else None
        if not user:
            return None
        org_atoms = {
            atom
            for atom in self.database.effective_atoms_for_user(user["id"])
            if not atom.startswith("repo:")
        }
        return user, principal_for_user(user, frozenset(org_atoms))

    def _bearer_principal(self, request: Request):
        from ..agentkeys import AGENT_KEY_PREFIX, AgentKeyDenied, resolve_agent_bearer
        from ..rbac import principal_for_key

        header = request.headers.get("authorization") or ""
        if not header.startswith(f"Bearer {AGENT_KEY_PREFIX}"):
            return None
        raw = header[7:].strip()
        try:
            context = resolve_agent_bearer(raw, self.database, ())
        except AgentKeyDenied:
            return None
        key = request.state.agent_key = context["key"]
        self.database.touch_agent_key(key["id"], _utcnow_iso())
        return AgentOwner(context["user"], key["id"], request), principal_for_key(key, context["user"])

    def authenticate(self, request: Request, atom: str):
        """401 unauthenticated; 403 authenticated but lacking the atom."""
        if not self.enabled():
            raise HTTPException(status_code=404, detail="Not found.")
        header = request.headers.get("authorization") or ""
        from ..agentkeys import AGENT_KEY_PREFIX  # noqa: PLC0415

        if header.startswith(f"Bearer {AGENT_KEY_PREFIX}"):
            principal = self._bearer_principal(request)
            if principal is None:
                audit_event(
                    self.database, self.get_settings(), principal_kind="agent", principal_id=None,
                    action=atom, outcome="deny", reason="Unrecognized agent key",
                    resource=request.url.path, client_ip=self._client_ip(request),
                    request_id=self._request_id(request),
                )
                raise HTTPException(status_code=401, detail="This agent key was not recognized.")
        else:
            principal = self._session_principal(request)
            if principal is None:
                raise HTTPException(status_code=401, detail="Sign in or present an agent API key.")
        user, who = principal
        resource = request.url.path
        if atom == "hub:pull" and resource.endswith("/repo") and request.query_params.get("FilePath"):
            resource += "/" + request.query_params["FilePath"][:500]
        allowed = authorize(
            who,
            atom,
            database=self.database,
            settings=self.get_settings(),
            resource=resource,
            client_ip=self._client_ip(request),
            request_id=self._request_id(request),
        )
        if not allowed:
            logger.info("hub deny atom=%s", atom)
            raise HTTPException(status_code=403, detail="This principal does not grant that action.")
        return user

    # ------------------------------------------------------------------
    # Visibility
    # ------------------------------------------------------------------
    def visible_copy(self, repo_id: str, user: dict[str, Any]):
        try:
            validated = validate_repo_id(repo_id)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        rows = self.database.find_visible_local_models(user["id"], validated)
        if len(rows) != 1:
            if len(rows) > 1:
                logger.info("hub deny ambiguous source repo=%s", repo_id)
                raise HTTPException(
                    status_code=409,
                    detail="This repository exists from more than one source.",
                )
            raise HTTPException(status_code=404, detail="Not found.")
        model = rows[0]
        self.upload_atom(user, model, "repo:read")
        return model

    def upload_atom(self, user: dict[str, Any], model: dict[str, Any], atom: str) -> None:
        if model.get("source") != _USER_UPLOAD:
            return
        repo = self.database.get_owned_repository(model["repo_id"])
        owner = repo.get("owner_id") if repo else None
        if atom == "repo:read" and repo and repo.get("visibility") == "shared":
            return
        extra = set(self.database.repo_grant_atoms(model["repo_id"], user["id"]))
        if owner and user["id"] == owner:
            extra |= {"repo:read", "repo:download", "repo:admin", "repo:delete"}
        org_atoms = {
            item for item in self.database.effective_atoms_for_user(user["id"]) if not item.startswith("repo:")
        }
        principal = principal_for_user(user, frozenset(org_atoms | extra))
        if not authorize(
            principal,
            atom,
            database=self.database,
            settings=self.get_settings(),
            resource=model["repo_id"],
            acting_user=user,
        ):
            logger.info("hub deny repo atom=%s repo=%s", atom, model["repo_id"])
            raise HTTPException(status_code=404, detail="Not found.")

    def require_pull(self, user: dict[str, Any], model: dict[str, Any]) -> None:
        self.upload_atom(user, model, "repo:download")

    # ------------------------------------------------------------------
    # Storage scans
    # ------------------------------------------------------------------
    def model_root(self, model: dict[str, Any]) -> Path:
        declared = find_location(self.locations, model.get("location"))
        root = (declared or self.locations[0]).root
        target = (root / model["relative_path"]).resolve()
        resolved_root = root.resolve()
        if target != resolved_root and resolved_root not in target.parents:
            raise HTTPException(status_code=500, detail="A storage record pointed outside its declared location.")
        return target

    def file_records(self, model: dict[str, Any], limit: int = 5000) -> list[dict[str, Any]]:
        if model["storage_backend"] == "s3":
            remote = self.model_storage.list_repository_files(model["repo_id"], limit=limit, source=model["source"])
            return remote["files"] if remote else []
        root = self.model_root(model)
        records: list[dict[str, Any]] = []
        if not root.is_dir():
            return records
        import os

        for current, directories, names in os.walk(root):
            directories[:] = [
                name for name in directories if name != ".cache" and not name.startswith(".")
            ]
            for name in names:
                if name.startswith("."):
                    continue
                path = Path(current) / name
                if path.is_symlink():
                    continue
                relative = path.relative_to(root).as_posix()
                try:
                    stat = path.stat()
                except OSError:
                    continue
                records.append({"path": relative, "size": stat.st_size, "modified_at": _utcnow_iso()})
        records.sort(key=lambda item: item["path"])
        return records

    def readme(self, model: dict[str, Any]) -> str | None:
        try:
            root = self.model_root(model)
        except HTTPException:
            return None
        for name in ("README.md", "readme.md", "Readme.md", "card.md"):
            candidate = root / name
            if candidate.is_file() and not candidate.is_symlink():
                try:
                    return candidate.read_text(encoding="utf-8", errors="replace")[:65536]
                except OSError:
                    return None
        return None

    # ------------------------------------------------------------------
    # Bytes
    # ------------------------------------------------------------------
    @staticmethod
    def _range_bounds(request: Request, size: int):
        header = request.headers.get("range")
        if not header:
            return None
        match = _RANGE_RE.match(header.strip())
        if not match:
            return None
        start_raw, end_raw = match.groups()
        if not start_raw and end_raw:
            suffix = int(end_raw)
            start, end = max(0, size - suffix), size - 1
            if suffix == 0:
                return None
        else:
            start = int(start_raw) if start_raw else 0
            end = int(end_raw) if end_raw else size - 1
        if start >= size or start > end:
            return None
        end = min(end, size - 1)
        return start, end

    def resolve_response(self, model: dict[str, Any], path: str, request: Request):
        if model["storage_backend"] == "s3" and model.get("cached", 1) == 0:
            raise HTTPException(
                status_code=404,
                detail="This copy is stored in object storage and is not materialized locally; restore it first.",
            )
        root = self.model_root(model)
        parts = PurePosixPath(path)
        if any(part in ("..", "") or part.startswith(".") for part in parts.parts):
            raise HTTPException(status_code=404, detail="Not found.")
        target = (root / path).resolve()
        if root != target and root not in target.parents:
            raise HTTPException(status_code=404, detail="Not found.")
        if not target.is_file() or target.is_symlink():
            raise HTTPException(status_code=404, detail="Not found.")
        size = target.stat().st_size
        byte_range = self._range_bounds(request, size)
        if request.headers.get("range") and byte_range is None:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})

        sha = model.get("sha")
        common = {
            "Content-Disposition": f'inline; filename="{target.name}"',
            "Accept-Ranges": "bytes",
            "ETag": f'"{sha or f"{size}-{int(target.stat().st_mtime)}"}"',
            "Cache-Control": "private, max-age=60",
        }
        if sha:
            common["X-Repo-Commit"] = sha

        def stream(offset: int, end: int):
            with target.open("rb") as handle:
                handle.seek(offset)
                remaining = end - offset + 1
                while remaining > 0:
                    chunk = handle.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        if byte_range is None:
            return StreamingResponse(
                stream(0, size - 1),
                media_type=_content_type(path),
                headers={**common, "Content-Length": str(size)},
            )
        start, end = byte_range
        return StreamingResponse(
            stream(start, end),
            status_code=206,
            media_type=_content_type(path),
            headers={
                **common,
                "Content-Length": str(end - start + 1),
                "Content-Range": f"bytes {start}-{end}/{size}",
            },
        )
