"""Model Context Protocol server over the agent-key API.

Agents that speak MCP connect here the way a browser connects to the
web app: the same library and the same visibility rules. The transport is the streamable-HTTP shape of the protocol in
its ``2025-06-18`` form — one JSON-RPC message per POST, answered with
a single JSON response — stateless: no sessions, no SSE streams, no
server-to-client requests for a library that acts only when asked.

A session uses its role plus group permissions. A key uses its own
scopes. Both resolve models against the acting account's visibility.

Tool failures are reported inside ``tools/call`` results (``isError``)
per the protocol, so an LLM sees the reason and can self-correct;
protocol-level errors are reserved for framing: unknown methods,
malformed JSON, rejected batches.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .brand import BRAND
from .config import repository_path, settings as app_settings
from .deletion import DeletionError, delete_selected_files, delete_whole_copy
from .planning import SelectionError, resolve_selection
from .sources import SourceRegistry, validate_source_id
from .updates import UpdateApplyError, apply_paths, exact_patterns
from .verify import VerifyError, verify_copy
from .watch import WatchError

MCP_PROTOCOL_VERSION = "2025-06-18"
JSONRPC_VERSION = "2.0"

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602

MAX_TEXT_CONTENT = 240_000


class McpToolError(ValueError):
    """A tool-origin failure that belongs inside an isError result."""


@dataclass
class McpServices:
    """Everything the tool handlers reuse from the application."""

    database: Any
    hub: Any
    downloads: Any
    indexer: Any
    model_storage: Any
    settings: Any
    rescan_index: Callable[[], dict[str, Any]] | None = None
    tracked_update_diff: Callable[..., dict[str, Any]] | None = None
    watch_ensure: Callable[..., Any] | None = None
    locations: list = field(default_factory=list)
    # Request-local metadata. Never copy arbitrary tool arguments or
    # exception text to the audit log or the key's request history.
    # None identifies key-based dispatch. An empty session has no permissions.
    session_permissions: frozenset[str] | None = None
    tool: str | None = None
    tool_outcome: str | None = None
    tool_reason: str | None = None
    tool_resource: str | None = None
    upload_allowed: Callable[[dict, dict, str], bool] | None = None


def _rpc_result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": result}


def _rpc_error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": JSONRPC_VERSION,
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def parse_error_response() -> dict[str, Any]:
    """The framed error for a body that never parsed as JSON."""
    return _rpc_error(None, PARSE_ERROR, "Invalid JSON payload.")


def _text_call_result(result: dict[str, Any]) -> dict[str, Any]:
    text = json.dumps(result, indent=2)
    return {
        "content": [
            {
                "type": "text",
                "text": text[:MAX_TEXT_CONTENT],
            }
        ],
        "structuredContent": result,
    }


def tool_definitions(registry: SourceRegistry | None = None) -> list[dict[str, Any]]:
    """The tools an MCP client sees from ``tools/list``."""
    upstream: dict[str, Any] = {
        "type": "string",
        "description": "Upstream source id. Defaults to the deployment's primary source.",
    }
    if registry is not None:
        if registry.primary_id is not None:
            upstream["enum"] = [profile.id for profile in registry.enabled_sources()]
            upstream["default"] = registry.primary_id
        else:
            upstream["description"] = "No upstream sources are enabled."
    stored = {
        "type": "string",
        "description": "Stored source id from library_list. Required when several visible copies share this repo_id.",
    }
    return [
        {
            "name": "search_models",
            "description": (
                "Search the Model Hub by keyword with optional task filter; "
                "returns catalog metadata (downloads, likes, sizes) for each match."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Free-text search terms."},
                    "sort": {
                        "type": "string",
                        "enum": ["trending", "downloads", "updated", "likes"],
                    },
                    "task": {"type": "string", "description": "Pipeline tag filter."},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                    "source": upstream,
                },
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
            "requiredScope": "search",
            "requiredPermission": "models:read",
        },
        {
            "name": "model_details",
            "description": (
                "Full Hub record for one repository: revision, file list with "
                "sizes and blob ids, totals, and the source link."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_id": {"type": "string", "description": "org/name on the Hub."},
                    "revision": {"type": "string", "description": "Revision or commit. Defaults to the selected source’s default revision."},
                    "source": upstream,
                },
                "required": ["repo_id"],
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
            "requiredScope": "search",
            "requiredPermission": "models:read",
        },
        {
            "name": "library_list",
            "description": (
                "List the stored model copies visible to this key's owner, "
                "with sizes, locations, and staleness timestamps."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Substring filter."},
                    "source": {"type": "string", "description": "Filter visible copies by stored source id."},
                },
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": False},
            "requiredScope": "read",
            "requiredPermission": "models:read",
        },
        {
            "name": "model_files",
            "description": (
                "Enumerate the files of one stored copy as they exist on "
                "disk (or object storage), with per-file sizes."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {"repo_id": {"type": "string"}, "source": stored},
                "required": ["repo_id"],
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": False},
            "requiredScope": "read",
            "requiredPermission": "models:read",
        },
        {
            "name": "check_updates",
            "description": (
                "Compare a stored copy against the tracked revision upstream: "
                "changed, added, and removed files, and what a refetch would transfer."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {"repo_id": {"type": "string"}, "source": stored},
                "required": ["repo_id"],
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
            "requiredScope": "read",
            "requiredPermission": "models:read",
        },
        {
            "name": "verify_copy",
            "description": (
                "Attest a stored copy against its manifest: present, missing, "
                "and size-drifted files plus untracked extras. Reports and never mutates."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {"repo_id": {"type": "string"}, "source": stored},
                "required": ["repo_id"],
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": False},
            "requiredScope": "read",
            "requiredPermission": "models:read",
        },
        {
            "name": "storage_locations",
            "description": "The declared storage locations and which one is primary.",
            "inputSchema": {"type": "object", "properties": {}},
            "annotations": {"readOnlyHint": True, "openWorldHint": False},
            "requiredScope": "read",
            "requiredPermission": "models:read",
        },
        {
            "name": "plan_download",
            "description": (
                "Dry-run a download: resolve the revision, select the files the "
                "mode and patterns imply, and return sizes to transfer — nothing stored, nothing queued."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_id": {"type": "string"},
                    "revision": {"type": "string"},
                    "mode": {
                        "type": "string",
                        "enum": ["full", "safetensors", "gguf", "metadata", "custom"],
                    },
                    "gguf_path": {"type": "string", "description": "Required when mode is gguf."},
                    "include_patterns": {"type": "array", "items": {"type": "string"}},
                    "exclude_patterns": {"type": "array", "items": {"type": "string"}},
                    "exclude_unsafe": {"type": "boolean"},
                    "source": upstream,
                },
                "required": ["repo_id"],
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
            "requiredScope": "read",
            "requiredPermission": "models:read",
        },
        {
            "name": "queue_download",
            "description": (
                "Queue a download into the library with the same selection "
                "options as plan_download. Repeats return the existing job. "
                "By default this also watches the repository for upstream change."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_id": {"type": "string"},
                    "revision": {"type": "string"},
                    "mode": {
                        "type": "string",
                        "enum": ["full", "safetensors", "gguf", "metadata", "custom"],
                    },
                    "gguf_path": {"type": "string"},
                    "include_patterns": {"type": "array", "items": {"type": "string"}},
                    "exclude_patterns": {"type": "array", "items": {"type": "string"}},
                    "exclude_unsafe": {"type": "boolean"},
                    "watch": {
                        "type": "boolean",
                        "description": "Also watch the repository for updates (default true).",
                    },
                    "source": upstream,
                },
                "required": ["repo_id"],
            },
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": True,
            },
            "requiredScope": "queue",
            "requiredPermission": "models:download",
        },
        {
            "name": "download_status",
            "description": (
                "Report one download job exactly, or the recent jobs when no "
                "id is given, including progress and errors."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {"download_id": {"type": "string"}},
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": False},
            "requiredScope": "read",
            "requiredPermission": "models:read",
        },
        {
            "name": "queue_update",
            "description": (
                "Refetch changed or missing files of a stored copy through the "
                "update flow. Pass no paths to take every applyable row."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_id": {"type": "string"},
                    "source": stored,
                    "paths": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["repo_id"],
            },
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": False,
                "idempotentHint": False,
                "openWorldHint": True,
            },
            "requiredScope": "queue",
            "requiredPermission": "models:download",
        },
        {
            "name": "move_copy",
            "description": (
                "Move a stored copy between declared storage locations. "
                "Staged on the destination, verified, then the source is removed last."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_id": {"type": "string"},
                    "source": stored,
                    "destination": {"type": "string", "description": "Declared location name."},
                },
                "required": ["repo_id", "destination"],
            },
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": False,
                "idempotentHint": False,
                "openWorldHint": False,
            },
            "requiredScope": "mutate",
            "requiredPermission": "library:move",
        },
        {
            "name": "delete_files",
            "description": (
                "Delete chosen files from one stored copy. The manifest "
                "travels with what remains; the copy stays in the library."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_id": {"type": "string"},
                    "source": stored,
                    "paths": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                },
                "required": ["repo_id", "paths"],
            },
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": True,
                "idempotentHint": False,
                "openWorldHint": False,
            },
            "requiredScope": "mutate",
            "requiredPermission": "library:delete",
        },
        {
            "name": "delete_copy",
            "description": (
                "Remove an entire stored copy from the library. Requires "
                "confirmation=repo_id exactly, like the HTTP API; the whole "
                "directory is deleted."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_id": {"type": "string"},
                    "source": stored,
                    "confirmation": {
                        "type": "string",
                        "description": "Repeat repo_id exactly to confirm.",
                    },
                },
                "required": ["repo_id", "confirmation"],
            },
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": True,
                "idempotentHint": False,
                "openWorldHint": False,
            },
            "requiredScope": "mutate",
            "requiredPermission": "library:delete",
        },
        {
            "name": "rescan_storage",
            "description": (
                "Walk every declared location and object storage, rebuilding "
                "the index from what is actually on disk."
            ),
            "inputSchema": {"type": "object", "properties": {}},
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            },
            "requiredScope": "mutate",
            "requiredPermission": "library:scan",
        },
    ]


def _require_scope(scopes: set[str], required: str) -> None:
    if required not in scopes:
        raise McpToolError(
            f"This agent key lacks the '{required}' scope required for that tool."
        )


def _requested_source(args: dict[str, Any]) -> str | None:
    if "source" not in args:
        return None
    value = args["source"]
    if not isinstance(value, str):
        raise McpToolError("source must be a source id.")
    try:
        return validate_source_id(value)
    except ValueError as error:
        raise McpToolError(str(error)) from error


def _resolve_source(services: McpServices, args: dict[str, Any]) -> str:
    requested = _requested_source(args)
    hub = services.hub
    registry = getattr(hub, "sources", None)
    if registry is None:
        return requested or getattr(hub, "primary_id", None) or "huggingface"
    try:
        profile = registry.resolve(requested)
    except Exception as error:
        raise McpToolError(str(error)) from error
    return profile.id


def _revision(services: McpServices, args: dict[str, Any], source: str) -> str:
    revision = str(args.get("revision") or "").strip()
    registry = getattr(services.hub, "sources", None)
    if registry is not None and revision in ("", "main"):
        return registry.resolve(source).capabilities.default_revision
    return revision or "main"


def _visible_model(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    repo_id = str(args.get("repo_id") or "")
    try:
        from .config import validate_repo_id

        validated = validate_repo_id(repo_id)
    except ValueError as error:
        raise McpToolError(str(error)) from error
    # A stored copy remains available even when its upstream has been disabled.
    source = _requested_source(args)
    rows = services.database.find_visible_local_models(user["id"], validated)
    if source is not None:
        rows = [row for row in rows if row["source"] == source]
    if not rows:
        raise McpToolError(f"Local model not found: {repo_id}")
    if len(rows) > 1:
        names = ", ".join(sorted(row["source"] for row in rows))
        raise McpToolError(
            f"This repository is stored from more than one source ({names}); "
            "specify which copy you mean with a source."
        )
    model = rows[0]
    services.tool_resource = f"{model['source']}/{model['repo_id']}"
    if model["source"] == "user-upload":
        required = {
            "delete_files": "repo:delete",
            "delete_copy": "repo:delete",
            "move_copy": "repo:admin",
        }.get(services.tool)
        if required and (not services.upload_allowed or not services.upload_allowed(user, model, required)):
            services.tool_outcome = "denied"
            services.tool_reason = f"Missing permission: {required}"
            raise McpToolError(f"Local model not found: {repo_id}")
    return model


def _model_root(services: McpServices, model: dict[str, Any]) -> Path:
    """Resolve a copy's directory through its declared location.

    Mirrors the application's model_root: records whose location is
    undeclared fall back to the first (primary) location.
    """
    from .locations import find_location

    declared = find_location(services.locations, model.get("location"))
    root = (declared or services.locations[0]).root
    target = (root / model["relative_path"]).resolve()
    resolved_root = root.resolve()
    if target != resolved_root and resolved_root not in target.parents:
        raise ValueError("A storage record pointed outside its declared location.")
    return target


def _tool_search_models(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    sort = args.get("sort") or "trending"
    if sort not in ("trending", "downloads", "updated", "likes"):
        raise McpToolError("sort must be trending, downloads, updated, or likes.")
    limit = int(args.get("limit") or 30)
    source = _resolve_source(services, args)
    bounded = max(1, min(limit, 50))
    try:
        items = services.hub.search_models(
            str(args.get("query") or ""),
            sort,
            str(args.get("task") or ""),
            "",
            "",
            "",
            bounded,
            source=source,
        )
    except ValueError as error:
        raise McpToolError(str(error)) from error
    except Exception as error:
        raise McpToolError(f"Hub search failed: {error}") from error
    local_ids = {
        model["repo_id"]
        for model in services.database.list_visible_local_models(user["id"])
        if model["source"] == source
    }
    for item in items:
        item["local"] = item["id"] in local_ids
        item["source"] = source
    return {"items": items, "count": len(items), "source": source}


def _tool_model_details(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    repo_id = str(args.get("repo_id") or "")
    from .config import validate_repo_id

    try:
        validated = validate_repo_id(repo_id)
    except ValueError as error:
        raise McpToolError(str(error)) from error
    source = _resolve_source(services, args)
    try:
        details = services.hub.model_details(
            validated, _revision(services, args, source), source=source
        )
    except Exception as error:
        raise McpToolError(f"Hub details failed: {error}") from error
    details["local"] = bool(
        services.database.get_visible_local_model(user["id"], validated, source=source)
    )
    details["source"] = source
    return details


def _tool_library_list(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    source = _requested_source(args)
    items = services.database.list_visible_local_models(user["id"], str(args.get("query") or ""))
    if source is not None:
        items = [item for item in items if item["source"] == source]
    return {
        "items": items,
        "count": len(items),
        "total_bytes": sum(item["size_bytes"] for item in items),
    }


def _tool_model_files(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    model = _visible_model(services, user, args)
    root = _model_root(services, model)
    if model["storage_backend"] == "s3" and (not model["cached"] or not root.is_dir()):
        remote = services.model_storage.list_repository_files(model["repo_id"], source=model["source"])
        if not remote:
            raise McpToolError(f"S3 model files were not found for {model['repo_id']}.")
        return {**remote, "source": model["source"]}
    result = services.indexer.files_for_model(model["repo_id"], source=model["source"])
    if not result:
        raise McpToolError(f"Local model not found: {model['repo_id']}")
    return {**result, "source": model["source"]}


def _tool_check_updates(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    if services.tracked_update_diff is None:
        raise McpToolError("Update checking is not available in this deployment.")
    model = _visible_model(services, user, args)
    diff = services.tracked_update_diff(model, _model_root(services, model))
    return {**diff, "source": model["source"]}


def _tool_verify_copy(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    model = _visible_model(services, user, args)
    try:
        return {**verify_copy(_model_root(services, model)), "source": model["source"]}
    except VerifyError as error:
        raise McpToolError(str(error)) from error


def _tool_storage_locations(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    from .locations import find_location

    primary = find_location(services.locations, "primary")
    return {
        "items": [
            {"name": location.name, "root": str(location.root)}
            for location in services.locations
        ],
        "primary": primary.name if primary else None,
        "count": len(services.locations),
    }


def _download_options(args: dict[str, Any]) -> dict[str, Any]:
    mode = args.get("mode") or "full"
    if mode not in ("full", "safetensors", "gguf", "metadata", "custom"):
        raise McpToolError("mode must be full, safetensors, gguf, metadata, or custom.")
    include = args.get("include_patterns")
    exclude = args.get("exclude_patterns")
    if include is not None and not (isinstance(include, list) and all(isinstance(i, str) for i in include)):
        raise McpToolError("include_patterns must be a list of strings.")
    if exclude is not None and not (isinstance(exclude, list) and all(isinstance(i, str) for i in exclude)):
        raise McpToolError("exclude_patterns must be a list of strings.")
    return {
        "mode": mode,
        "gguf_path": str(args.get("gguf_path") or ""),
        "exclude_unsafe": bool(args.get("exclude_unsafe")),
        "custom_include": list(include or []),
        "custom_exclude": list(exclude or []),
    }


def _tool_plan_download(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    from .config import validate_repo_id

    try:
        validated = validate_repo_id(str(args.get("repo_id") or ""))
    except ValueError as error:
        raise McpToolError(str(error)) from error
    options = _download_options(args)
    try:
        selection = resolve_selection(
            options["mode"],
            gguf_path=options["gguf_path"],
            custom_include=options["custom_include"],
            custom_exclude=options["custom_exclude"],
            exclude_unsafe=options["exclude_unsafe"],
        )
    except SelectionError as error:
        raise McpToolError(str(error)) from error
    source = _resolve_source(services, args)
    revision = _revision(services, args, source)
    target = repository_path(validated, services.settings.model_storage, source=source)
    try:
        details = services.downloads.hub.model_details(
            validated, revision, source=source
        )
        plan, _ = services.downloads._plan(
            validated, revision, selection, target, details, source
        )
    except Exception as error:
        raise McpToolError(f"Planning failed: {error}") from error
    return {"status": "planned", "source": source, "plan": plan.to_payload()}


def _tool_queue_download(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    options = _download_options(args)
    source = _resolve_source(services, args)
    try:
        job = services.downloads.queue(
            str(args.get("repo_id") or ""),
            _revision(services, args, source),
            options["mode"],
            user_id=user["id"],
            gguf_path=options["gguf_path"],
            exclude_unsafe=options["exclude_unsafe"],
            custom_include=options["custom_include"],
            custom_exclude=options["custom_exclude"],
            source=source,
        )
    except ValueError as error:
        raise McpToolError(str(error)) from error
    result: dict[str, Any] = {"status": "queued", "source": source, "job": job}
    if args.get("watch", True):
        # D13 default: the download subscribes its owner. A failed
        # subscription must not misreport the queued download.
        if services.watch_ensure is not None:
            try:
                services.watch_ensure(str(args.get("repo_id") or ""), user["id"], source=source)
            except WatchError as error:
                result["watch_error"] = str(error)
    return result


def _tool_download_status(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    download_id = args.get("download_id")
    if download_id:
        job = services.database.get_download(str(download_id))
        if not job or (
            job.get("user_id") != user["id"]
            and not (user["role"] == "admin" and job.get("user_id") is None)
        ):
            raise McpToolError("Download not found")
        return {"job": job}
    jobs = services.database.list_downloads(user_id=user["id"], include_unowned=False)
    active = sum(job["status"] in ("queued", "preparing", "downloading") for job in jobs)
    jobs = jobs[:25]
    return {"items": jobs, "count": len(jobs), "active": active}


def _tool_queue_update(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    if services.tracked_update_diff is None:
        raise McpToolError("Update application is not available in this deployment.")
    model = _visible_model(services, user, args)
    if services.database.find_active_download(model["repo_id"], source=model["source"]):
        raise McpToolError("Wait for the active download to finish before updating this model.")
    diff = services.tracked_update_diff(model, _model_root(services, model))
    requested = args.get("paths")
    if requested is None:
        paths = None
    else:
        if not (isinstance(requested, list) and all(isinstance(item, str) for item in requested)):
            raise McpToolError("paths must be a list of strings.")
        paths = requested
    try:
        applyable = apply_paths(diff, paths)
    except UpdateApplyError as error:
        raise McpToolError(str(error)) from error
    if not applyable:
        raise McpToolError("Nothing to update: this copy already matches the upstream revision.")
    try:
        job = services.downloads.queue(
            model["repo_id"],
            diff["upstream"]["sha"],
            mode="custom",
            user_id=user["id"],
            custom_include=exact_patterns(applyable),
            update_merge=True,
            source=model["source"],
        )
    except ValueError as error:
        raise McpToolError(str(error)) from error
    return {"status": "queued", "source": model["source"], "paths": applyable, "job": job}


def _require_declared(services: McpServices, name: str) -> Any:
    from .locations import find_location

    location = find_location(services.locations, name)
    if not location:
        raise McpToolError(f"Unknown storage location '{name}'.")
    return location


def _tool_move_copy(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    from .moves import MoveError, apply_move, build_move_plan

    model = _visible_model(services, user, args)
    if model["storage_backend"] != "filesystem":
        raise McpToolError(
            "S3-backed copies are moved by restoring or evicting the local cache instead."
        )
    if services.database.find_active_download(model["repo_id"], source=model["source"]):
        raise McpToolError("Wait for the active download to finish before moving this model.")
    source = _require_declared(services, str(model.get("location") or "primary"))
    destination = _require_declared(services, str(args.get("destination") or ""))
    if destination.name == source.name:
        raise McpToolError("This copy is already stored on that location.")
    try:
        try:
            free_bytes: int | None = shutil.disk_usage(destination.root).free
        except OSError:
            free_bytes = None
        plan = build_move_plan(
            model["repo_id"],
            source,
            destination,
            model["relative_path"],
            destination_free_bytes=free_bytes,
        )
        result = apply_move(plan, source, destination, indexer=services.indexer)
    except MoveError as error:
        raise McpToolError(str(error)) from error
    return {"status": "moved", "source": model["source"], **result}


def _tool_delete_files(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    paths = args.get("paths")
    if not (isinstance(paths, list) and paths and all(isinstance(item, str) for item in paths)):
        raise McpToolError("paths must be a non-empty list of strings.")
    if len(paths) > 200:
        raise McpToolError("Delete at most 200 files per call.")
    model = _visible_model(services, user, args)
    if services.database.find_active_download(model["repo_id"], source=model["source"]):
        raise McpToolError("Wait for the active download to finish before deleting files.")
    try:
        summary = delete_selected_files(
            model["repo_id"],
            _model_root(services, model),
            [str(path) for path in paths],
            storage_backend=model["storage_backend"],
        )
    except DeletionError as error:
        raise McpToolError(str(error)) from error
    services.indexer.index_path(_model_root(services, model))
    services.model_storage.sync_repository(model["repo_id"], _model_root(services, model), source=model["source"])
    return {**summary, "source": model["source"]}


def _tool_delete_copy(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    # Same contract as DELETE /api/local-models/{repo_id}: the caller
    # types the exact repo id. An agent acting on a prompt injection
    # cannot destroy a copy without spelling its name.
    confirmation = args.get("confirmation")
    if confirmation != args.get("repo_id"):
        raise McpToolError(
            "Refusing to delete: pass confirmation=repo_id exactly to "
            "remove an entire stored copy."
        )
    model = _visible_model(services, user, args)
    if services.database.find_active_download(model["repo_id"], source=model["source"]):
        raise McpToolError("Wait for the active download to finish before deleting this model.")
    try:
        delete_whole_copy(
            model["repo_id"],
            _model_root(services, model),
            model["repo_id"],
            model_storage=services.model_storage,
            source=model["source"],
            storage_root=services.settings.model_storage,
        )
    except DeletionError as error:
        raise McpToolError(str(error)) from error
    services.database.delete_local_model(model["repo_id"], source=model["source"])
    return {"status": "deleted", "source": model["source"], "repo_id": model["repo_id"]}


def _tool_rescan_storage(services: McpServices, user: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    if services.rescan_index is None:
        raise McpToolError("Storage rescanning is not available in this deployment.")
    result = services.rescan_index()
    return {
        "status": "rescanned",
        "indexed_models": result.get("count"),
        "local_count": result.get("local_count"),
        "remote_count": result.get("remote_count"),
        "remote_error": result.get("remote_error"),
        "scanned_at": result.get("scanned_at"),
    }


TOOL_HANDLERS: dict[str, Callable[[McpServices, dict[str, Any], dict[str, Any]], dict[str, Any]]] = {
    "search_models": _tool_search_models,
    "model_details": _tool_model_details,
    "library_list": _tool_library_list,
    "model_files": _tool_model_files,
    "check_updates": _tool_check_updates,
    "verify_copy": _tool_verify_copy,
    "storage_locations": _tool_storage_locations,
    "plan_download": _tool_plan_download,
    "queue_update": _tool_queue_update,
    "download_status": _tool_download_status,
    "queue_download": _tool_queue_download,
    "move_copy": _tool_move_copy,
    "delete_files": _tool_delete_files,
    "delete_copy": _tool_delete_copy,
    "rescan_storage": _tool_rescan_storage,
}


def _tool_policy(name: str) -> tuple[str, str] | None:
    for tool in tool_definitions():
        if tool["name"] == name:
            return tool["requiredScope"], tool["requiredPermission"]
    return None


def _audit_resource(arguments: Any) -> str | None:
    from .config import validate_repo_id
    from .sources import SOURCE_ID_PATTERN

    if not isinstance(arguments, dict):
        return None
    repo_id = arguments.get("repo_id")
    if not isinstance(repo_id, str) or len(repo_id) > 300:
        return None
    try:
        repo_id = validate_repo_id(repo_id)
    except ValueError:
        return None
    source = arguments.get("source")
    if isinstance(source, str) and SOURCE_ID_PATTERN.fullmatch(source):
        return f"{source}/{repo_id}"
    return repo_id


def call_tool(
    name: str,
    arguments: dict[str, Any] | None,
    user: dict[str, Any],
    scopes: set[str],
    services: McpServices,
) -> dict[str, Any]:
    """Run one tool, returning a CallToolResult-shaped dict."""
    policy = _tool_policy(name)
    if policy is None:
        raise LookupError(f"Unknown tool: {name}")
    scope, permission = policy
    services.tool = name
    services.tool_outcome = "denied"
    services.tool_resource = _audit_resource(arguments)
    try:
        if services.session_permissions is None:
            services.tool_reason = f"Missing scope: {scope}"
            _require_scope(scopes, scope)
        elif permission not in services.session_permissions:
            services.tool_reason = f"Missing permission: {permission}"
            raise McpToolError(f"This account lacks the '{permission}' permission required for that tool.")
        services.tool_outcome = "error"
        services.tool_reason = "Tool execution failed"
        handler = TOOL_HANDLERS[name]
        result = handler(services, user, arguments if isinstance(arguments, dict) else {})
        response = _text_call_result(result)
        services.tool_outcome = "success"
        services.tool_reason = None
        return response
    except McpToolError as error:
        return {
            "content": [{"type": "text", "text": str(error)}],
            "isError": True,
        }
    except Exception as error:  # tool-origin failure, LLM-owned, never a crash
        return {
            "content": [{"type": "text", "text": f"{error.__class__.__name__}: {error}"}],
            "isError": True,
        }


def initialize_result(client_protocol_version: Any) -> dict[str, Any]:
    return {
        "protocolVersion": MCP_PROTOCOL_VERSION,
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {
            "name": BRAND.display_name,
            "title": BRAND.display_name,
            "version": app_settings.app_version,
        },
        "instructions": (
            "A self-hosted model library. Discover repositories with "
            "search_models and model_details, inspect stored copies with "
            "library_list and model_files, check health with check_updates "
            "and verify_copy, preview with plan_download, then act with "
            "queue_download, queue_update, move_copy, or deletions. Acting "
            "through this server requires the matching account permission or agent key scope."
        ),
    }


def handle_mcp_message(
    payload: Any,
    user: dict[str, Any],
    scopes: set[str],
    services: McpServices,
) -> tuple[int, dict[str, Any] | None]:
    """Dispatch one JSON-RPC message; (status, response-or-None for notifications)."""
    if not isinstance(payload, dict):
        return 400, _rpc_error(None, INVALID_REQUEST, "A single JSON-RPC message object is expected.")
    if payload.get("jsonrpc") != JSONRPC_VERSION:
        return 400, _rpc_error(payload.get("id"), INVALID_REQUEST, "Missing jsonrpc 2.0 envelope.")
    method = payload.get("method")
    request_id = payload.get("id")
    if not isinstance(method, str) or not method:
        return 400, _rpc_error(request_id, INVALID_REQUEST, "Missing method.")
    is_request = "id" in payload and not isinstance(payload.get("id"), (dict, list))

    if method == "initialize":
        params = payload.get("params") or {}
        return 200, _rpc_result(request_id, initialize_result(params.get("protocolVersion")))
    if method == "ping":
        return 200, _rpc_result(request_id, {})
    if method == "tools/list":
        tools = [
            {key: value for key, value in tool.items() if key not in {"requiredScope", "requiredPermission"}}
            for tool in tool_definitions(getattr(services.hub, "sources", None))
        ]
        return 200, _rpc_result(request_id, {"tools": tools})
    if method == "tools/call":
        params = payload.get("params") or {}
        name = params.get("name") if isinstance(params, dict) else None
        if not isinstance(name, str) or name not in TOOL_HANDLERS:
            services.tool = "unknown"
            services.tool_outcome = "denied"
            services.tool_reason = "Unknown tool"
            return 400, _rpc_error(
                request_id, INVALID_PARAMS, f"Unknown tool: {name!r}"
            )
        result = call_tool(name, params.get("arguments"), user, scopes, services)
        return 200, _rpc_result(request_id, result)
    if method.startswith("notifications/"):
        if not is_request:
            return 202, None
        return 400, _rpc_error(request_id, INVALID_REQUEST, f"'{method}' is a notification.")
    return 400, _rpc_error(request_id, METHOD_NOT_FOUND, f"Method not found: {method}")
