"""HF downstream adapter — the /api/models surface.

Serves the read subset of the Hugging Face API over the local library.
Envelope is snake_case, as ``huggingface_hub`` parses it.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException, Query, Request


logger = logging.getLogger("hub")


def _siblings(api, model):
    return [
        {"rfilename": record["path"], "size": record.get("size")}
        for record in api.file_records(model)
    ]


def _payload(api, model, repo_id: str) -> dict[str, Any]:
    author = repo_id.split("/", 1)[0]
    return {
        "_id": f"user-upload/{repo_id}" if model.get("source") == "user-upload" else f"huggingface/{repo_id}",
        "id": repo_id,
        "modelId": repo_id,
        "author": author,
        "sha": model.get("sha"),
        "pipeline_tag": model.get("pipeline_tag"),
        "library_name": model.get("library_name"),
        "license": model.get("license"),
        "tags": model.get("tags") or [],
        "downloads": 0,
        "likes": 0,
        "private": model.get("source") == "user-upload",
        "gated": False,
        "lastModified": model.get("modified_at"),
        "siblings": _siblings(api, model),
    }


def register(router, api) -> None:
    def _gate():
        if "hf" not in api.providers():
            raise HTTPException(status_code=404, detail="Not found.")

    @router.get("/api/models")
    def hub_list(
        request: Request,
        user: dict = api.read,
        search: str = Query(default="", max_length=200),
        author: str = Query(default="", max_length=100),
        limit: int = Query(default=20, ge=1, le=100),
    ):
        _gate()
        models = api.database.query_visible_local_models(user["id"], query=search, sort="modified_at", order="desc")
        items = [
            _payload(api, model, model["repo_id"])
            for model in models
            if not author or model["repo_id"].startswith(f"{author}/")
        ][:limit]
        return items

    @router.get("/api/models/{repo_id:path}/tree/{revision}/{path:path}")
    def hub_tree_path(request: Request, repo_id: str, revision: str, path: str, user: dict = api.read):
        _gate()
        model = api.visible_copy(repo_id, user)
        prefix = path.rstrip("/") + "/" if path else ""
        return [
            {"type": "file", "path": record["path"], "size": record.get("size"), "lfs": {"size": record.get("size")}}
            for record in api.file_records(model)
            if record["path"].startswith(prefix)
        ]

    @router.get("/api/models/{repo_id:path}/tree/{revision}")
    def hub_tree_root(request: Request, repo_id: str, revision: str, user: dict = api.read):
        _gate()
        return hub_tree_path(request, repo_id, revision, "", user)

    @router.get("/api/models/{repo_id:path}")
    def hub_detail(request: Request, repo_id: str, user: dict = api.read):
        _gate()
        model = api.visible_copy(repo_id, user)
        return _payload(api, model, repo_id)

    @router.api_route("/{repo_id:path}/resolve/{revision}/{path:path}", methods=["GET", "HEAD"])
    def hub_resolve(request: Request, repo_id: str, revision: str, path: str, user: dict = api.pull):
        _gate()
        model = api.visible_copy(repo_id, user)
        api.require_pull(user, model)
        return api.resolve_response(model, path, request)

    @router.api_route("/{repo_id:path}/raw/{revision}/{path:path}", methods=["GET", "HEAD"])
    def hub_raw(request: Request, repo_id: str, revision: str, path: str, user: dict = api.pull):
        _gate()
        model = api.visible_copy(repo_id, user)
        api.require_pull(user, model)
        return api.resolve_response(model, path, request)

    @router.api_route("/resolve/{repo_id:path}/{revision}/{path:path}", methods=["GET", "HEAD"])
    def hub_resolve_alias(request: Request, repo_id: str, revision: str, path: str, user: dict = api.pull):
        _gate()
        model = api.visible_copy(repo_id, user)
        api.require_pull(user, model)
        return api.resolve_response(model, path, request)
