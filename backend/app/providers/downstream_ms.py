"""ModelScope downstream adapter — the first-class MS citizen.

Who this serves: clients built on modelscope-hub (``snapshot_download``,
``MsInsight``) and hand-rolled MS API users. The envelope, the routes,
and the byte path match the upstream service as captured in
``backend/tests/fixtures/ms/`` — every key here is either present there
or derived honestly from stored copies. Fields MS publishes that we
cannot honestly produce (``params``, ``model_category``) are omitted,
never invented; MS's own zone-fields precedent makes absence legal.

MS models only; datasets are not served here or fetched by this
deployment's provider.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import HTTPException, Query, Request

from .downstream import _utcnow_iso

logger = logging.getLogger("hub")


def _iso_z(value: str | None) -> str:
    """MS wire timestamps are UTC 'Z'-suffixed ISO."""
    if not value:
        return _utcnow_iso()
    return value.replace("+00:00", "Z")


def _tags(model) -> list[str]:
    tags = list(model.get("tags") or [])
    if model.get("license") and not any(t.startswith("license:") for t in tags):
        tags.append(f"license:{model['license']}")
    if model.get("library_name") and not any(t.startswith("library:") for t in tags):
        tags.append(f"library:{model['library_name']}")
    if model.get("pipeline_tag") and not any(t.startswith("task:") for t in tags):
        tags.append(f"task:{model['pipeline_tag']}")
    return tags


def _owner_name(repo_id: str):
    owner, _, name = repo_id.partition("/")
    return owner, name


def _description(api, model) -> str:
    if model.get("source") == "user-upload":
        repo = api.database.get_owned_repository(model["repo_id"])
        return (repo or {}).get("description") or ""
    return ""


def _model_item(api, model, repo_id: str) -> dict[str, Any]:
    owner, name = _owner_name(repo_id)
    return {
        "id": repo_id,
        "display_name": name,
        "description": _description(api, model),
        "downloads": 0,
        "likes": 0,
        "license": model.get("license"),
        "tasks": [model["pipeline_tag"]] if model.get("pipeline_tag") else [],
        "created_at": _iso_z(model.get("modified_at") or model.get("downloaded_at")),
        "last_modified": _iso_z(model.get("modified_at")),
        "file_size": model.get("size_bytes") or 0,
        "tags": _tags(model),
        "private": model.get("source") == "user-upload",
        "gated": False,
    }


def _detail(api, model, repo_id: str) -> dict[str, Any]:
    owner, name = _owner_name(repo_id)
    readme = api.readme(model)
    item = _model_item(api, model, repo_id)
    payload = {
        **item,
        "owner": owner,
        "repo_name": name,
        "visibility": "private" if model.get("source") == "user-upload" else "public",
    }
    if readme is not None:
        payload["readme"] = readme
    return payload


def _envelope(data: Any) -> dict[str, Any]:
    return {"success": True, "request_id": str(uuid.uuid4()), "data": data}


def _legacy_envelope(data: dict[str, Any]) -> dict[str, Any]:
    return {"Code": 200, "Success": True, "Message": "OK", "RequestId": str(uuid.uuid4()), "Data": data}


def register(router, api) -> None:
    def _gate():
        if "modelscope" not in api.providers():
            raise HTTPException(status_code=404, detail="Not found.")

    @router.get("/openapi/v1/models")
    def ms_list(
        request: Request,
        user: dict = api.read,
        PageNumber: int = Query(default=1, ge=1),
        PageSize: int = Query(default=10, ge=1),
        page_number: int | None = Query(default=None, ge=1),
        page_size: int | None = Query(default=None, ge=1),
        Search: str = Query(default="", max_length=200),
        search: str = Query(default="", max_length=200),
        sort: str = Query(default="", max_length=50),
        owner: str = Query(default="", max_length=100),
        task: str = Query(default="", max_length=100),
        library: str = Query(default="", max_length=100),
    ):
        _gate()
        number = page_number or PageNumber
        size = min(page_size or PageSize, 100)
        if number * size > 3000:
            raise HTTPException(status_code=400, detail="page_number * page_size must be <= 3000.")
        term = search or Search
        models = api.database.query_visible_local_models(user["id"], query=term, sort="modified_at", order="desc")
        if owner:
            models = [m for m in models if m["repo_id"].startswith(f"{owner}/")]
        if task:
            models = [m for m in models if (m.get("pipeline_tag") or "") == task]
        if library:
            models = [m for m in models if (m.get("library_name") or "") == library]
        total = len(models)
        page = models[(number - 1) * size : number * size]
        return _envelope({
            "models": [_model_item(api, m, m["repo_id"]) for m in page],
            "total_count": total,
            "page_number": number,
            "page_size": size,
        })

    @router.get("/openapi/v1/models/{owner}/{name}")
    def ms_detail(request: Request, owner: str, name: str, user: dict = api.read):
        _gate()
        repo_id = f"{owner}/{name}"
        model = api.visible_copy(repo_id, user)
        return _envelope(_detail(api, model, repo_id))

    @router.get("/api/v1/models/{repo_id:path}/repo/files")
    def ms_files(
        request: Request,
        repo_id: str,
        user: dict = api.read,
        Revision: str = Query(default="master"),
        Recursive: str = Query(default="True"),
        Root: str | None = Query(default=None),
    ):
        _gate()
        model = api.visible_copy(repo_id, user)
        files = api.file_records(model)
        if Root:
            prefix = Root.rstrip("/") + "/"
            files = [record for record in files if record["path"].startswith(prefix)]
        return _legacy_envelope({
            "Files": [
                {
                    "Path": record["path"],
                    "Name": record["path"].rsplit("/", 1)[-1],
                    "Size": record.get("size"),
                    "Type": "blob",
                    "Revision": model.get("sha") or "",
                }
                for record in files
            ],
            "IsVisual": False,
        })

    @router.api_route("/api/v1/models/{repo_id:path}/repo", methods=["GET", "HEAD"])
    def ms_resolve(
        request: Request,
        repo_id: str,
        user: dict = api.pull,
        Revision: str = Query(default="master"),
        FilePath: str = Query(default="", max_length=500),
    ):
        _gate()
        if not FilePath:
            raise HTTPException(status_code=400, detail="FilePath is required.")
        model = api.visible_copy(repo_id, user)
        api.require_pull(user, model)
        return api.resolve_response(model, FilePath, request)
