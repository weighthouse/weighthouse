"""ModelScope adapter tests: every request shape is pinned against the
platform as observed live on 2026-12-11 (see docs/sources.md)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.providers.modelscope import ModelScopeSource, dry_run_file
from app.sources import build_sources

SHA = "abc123" + "0" * 34
CDN_URL = "https://cdn.example.com/model.safetensors"


def _adapter(tmp_path: Path, handler, monkeypatch, **overrides):
    kwargs = dict(
        model_storage=(tmp_path / "models").resolve(),
        data_dir=(tmp_path / "data").resolve(),
        enable_modelscope=True,
        modelscope_endpoint="https://ms.test",
    )
    kwargs.update(overrides)
    token = kwargs.pop("token", None)
    settings = Settings(**kwargs)
    for name in ("MODELSCOPE_API_TOKEN", "MODELSCOPE_TOKEN", "MODELSCOPE_ENDPOINT", "SOURCES_JSON"):
        monkeypatch.delenv(name, raising=False)
    if token:
        monkeypatch.setenv("MODELSCOPE_API_TOKEN", token)
    registry = build_sources(settings)
    profile = registry.get("modelscope")
    adapter = ModelScopeSource(settings, profile)
    adapter._client = httpx.Client(
        transport=httpx.MockTransport(handler),
        follow_redirects=False,
        headers={"Accept": "application/json", "User-Agent": "library-test"},
    )
    adapter._anonymous = httpx.Client(
        transport=httpx.MockTransport(handler),
        follow_redirects=False,
        headers={"User-Agent": "library-test"},
    )
    return adapter


def _openapi_list(models):
    return {"success": True, "request_id": "req", "data": {
        "models": models, "total_count": len(models), "page_number": 1, "page_size": 30,
    }}


def _model(**overrides):
    model = {
        "id": "acme/rocket",
        "owner": "acme",
        "repo_name": "rocket",
        "display_name": "Rocket",
        "downloads": 1234,
        "likes": 56,
        "params": 500_000_000,
        "file_size": 1_000_000_000,
        "license": "apache-2.0",
        "gated": False,
        "private": False,
        "last_modified": "2026-12-01T00:00:00Z",
        "created_at": "2026-11-01T00:00:00Z",
        "tags": ["library:transformer", "task:text-generation", "license:apache-2.0"],
        "tasks": ["text-generation"],
    }
    model.update(overrides)
    return model


def test_search_maps_openapi_rows(tmp_path: Path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/openapi/v1/models"
        assert request.url.params.get("search") == "rocket"
        assert request.url.params.get("sort") == "default"
        assert request.url.params.get("task") == "text-generation"
        assert request.url.params.get("page_size") == "5"
        return httpx.Response(200, json=_openapi_list([_model()]))

    adapter = _adapter(tmp_path, handler, monkeypatch)
    items = adapter.search_models("rocket", sort="trending", task="text-generation", limit=5)
    assert len(items) == 1
    item = items[0]
    assert item["id"] == "acme/rocket"
    assert item["author"] == "acme"
    assert item["pipeline_tag"] == "text-generation"
    assert item["library_name"] == "transformers"
    assert item["license"] == "apache-2.0"
    assert item["parameter_count"] == 500_000_000
    assert item["downloads"] == 1234
    assert item["trending_score"] == 0.0


def test_search_filters_parameter_bucket_client_side(tmp_path: Path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_openapi_list([
            _model(id="acme/tiny", params=100_000_000),
            _model(id="acme/big", params=70_000_000_000),
        ]))

    adapter = _adapter(tmp_path, handler, monkeypatch)
    items = adapter.search_models("", parameters="min:1B,max:65B", limit=10)
    assert [item["id"] for item in items] == []
    items = adapter.search_models("", parameters="min:1B", limit=10)
    assert [item["id"] for item in items] == ["acme/big"]
    items = adapter.search_models("", parameters="max:1B", limit=10)
    assert [item["id"] for item in items] == ["acme/tiny"]


def test_search_rejects_app_filter(tmp_path: Path, monkeypatch):
    adapter = _adapter(tmp_path, lambda request: httpx.Response(200, json=_openapi_list([])), monkeypatch)
    with pytest.raises(ValueError):
        adapter.search_models("rocket", app="llama.cpp")


def test_search_author_falls_back_to_id_prefix(tmp_path: Path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        model = _model()
        del model["owner"]
        return httpx.Response(200, json=_openapi_list([model]))

    adapter = _adapter(tmp_path, handler, monkeypatch)
    assert adapter.search_models("rocket")[0]["author"] == "acme"


def test_revision_main_maps_to_master(tmp_path: Path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/models/acme/rocket/revisions":
            return httpx.Response(200, json={
                "Code": 200,
                "Data": {"RevisionMap": {
                    "Branches": [{"Revision": "master", "Sha": SHA}],
                    "Tags": [],
                }},
            })
        if request.url.path == "/openapi/v1/models/acme/rocket":
            return httpx.Response(200, json={"success": True, "data": _model()})
        if request.url.path == "/api/v1/models/acme/rocket/repo/files":
            assert request.url.params.get("Revision") == "master"
            return httpx.Response(200, json={"Code": 200, "Data": {"Files": []}})
        raise AssertionError(f"unexpected path {request.url.path}")

    adapter = _adapter(tmp_path, handler, monkeypatch)
    details = adapter.model_details("acme/rocket", "main")
    assert details["revision"] == "master"
    assert details["sha"] == SHA


def test_model_details_assembles_files_sizes_and_blobs(tmp_path: Path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/openapi/v1/models/acme/rocket":
            return httpx.Response(200, json={"success": True, "data": _model()})
        if path == "/api/v1/models/acme/rocket/revisions":
            return httpx.Response(200, json={
                "Code": 200,
                "Data": {"RevisionMap": {
                    "Branches": [{"Revision": "master", "Sha": SHA}],
                    "Tags": [],
                }},
            })
        if path == "/api/v1/models/acme/rocket/repo/files":
            assert request.url.params.get("Recursive") == "True"
            assert request.url.params.get("Revision") == "master"
            return httpx.Response(200, json={"Code": 200, "Data": {"Files": [
                {"Path": "config.json", "Size": 11, "Sha256": "c" * 64, "Type": "blob"},
                {"Path": "sub", "Type": "tree"},
                {"Path": "model.safetensors", "Size": 999, "Sha256": "b" * 64, "Type": "blob"},
            ]}})
        raise AssertionError(f"unexpected path {path}")

    adapter = _adapter(tmp_path, handler, monkeypatch)
    details = adapter.model_details("acme/rocket")
    assert [file["path"] for file in details["files"]] == ["model.safetensors", "config.json"]
    assert details["total_bytes"] == 1010
    assert details["files"][0]["blob_id"] == "b" * 64
    assert details["source_url"] == "https://ms.test/acme/rocket"
    assert details["security_status"] is None
    assert details["parameter_count"] == 500_000_000


def test_model_details_gated_denial_is_a_permission_error(tmp_path: Path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"success": False, "message": "approval required"})

    adapter = _adapter(tmp_path, handler, monkeypatch)
    with pytest.raises(PermissionError) as error:
        adapter.model_details("acme/gated")
    assert "MODELSCOPE_API_TOKEN" in str(error.value)


def test_sha_passthrough_for_pinned_revision(tmp_path: Path, monkeypatch):
    pinned = "f" * 40

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/models/acme/rocket/revisions":
            return httpx.Response(200, json={
                "Code": 200,
                "Data": {"RevisionMap": {"Branches": [], "Tags": []}},
            })
        if path == "/api/v1/models/acme/rocket/repo/files":
            assert request.url.params.get("Revision") == pinned
            return httpx.Response(200, json={"Code": 200, "Data": {"Files": []}})
        return httpx.Response(200, json={"success": True, "data": _model()})

    adapter = _adapter(tmp_path, handler, monkeypatch)
    details = adapter.model_details("acme/rocket", pinned)
    assert details["sha"] == pinned


def test_read_model_card_sanitizes_markup(tmp_path: Path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/resolve/master/README.md"):
            return httpx.Response(200, text="# Card\n<script>alert(1)</script>\nkeep me")
        raise AssertionError(request.url.path)

    adapter = _adapter(tmp_path, handler, monkeypatch)
    card = adapter.read_model_card("acme/rocket")
    assert "alert" not in card
    assert "keep me" in card


def test_read_model_card_missing_is_none(tmp_path: Path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    adapter = _adapter(tmp_path, handler, monkeypatch)
    assert adapter.read_model_card("acme/rocket") is None


def test_cross_host_redirect_never_carries_the_token(tmp_path: Path, monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, dict(request.headers)))
        if request.url.host == "ms.test":
            return httpx.Response(302, headers={"Location": CDN_URL})
        return httpx.Response(206, content=b"GGUF", headers={"Content-Range": "bytes 0-3/4"})

    adapter = _adapter(tmp_path, handler, monkeypatch, token="ms-secret-token")
    result = adapter.read_gguf_range("acme/rocket", "model.gguf", "master", "bytes=0-3")
    assert result["content"] == b"GGUF"
    cdn = {k.lower(): v for k, v in next(h for host, h in seen if host == "cdn.example.com").items()}
    assert "authorization" not in cdn
    assert cdn.get("range") == "bytes=0-3"
    endpoint = {k.lower(): v for k, v in next(h for host, h in seen if host == "ms.test").items()}
    assert endpoint.get("authorization") == "Bearer ms-secret-token"


def test_gguf_range_statuses(tmp_path: Path, monkeypatch):
    for status, expected in ((403, PermissionError), (404, FileNotFoundError), (416, ValueError)):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(status)

        adapter = _adapter(tmp_path, handler, monkeypatch)
        with pytest.raises(expected):
            adapter.read_gguf_range("acme/rocket", "model.gguf", "master", "bytes=0-3")


def test_unset_endpoint_probes_cn_then_falls_back_to_ai(tmp_path: Path, monkeypatch):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.host == "modelscope.cn":
            return httpx.Response(503)
        if request.url.host == "modelscope.ai":
            return httpx.Response(200, json={"success": True, "data": {"models": [], "total_count": 0}})
        raise AssertionError(request.url)

    adapter = _adapter(tmp_path, handler, monkeypatch, modelscope_endpoint=None)
    adapter.search_models("rocket", limit=1)
    assert any("modelscope.cn" in url for url in calls)
    assert any("modelscope.ai" in url for url in calls)


def test_dry_run_file_maps_to_planner_shape():
    entry = {"path": "model.safetensors", "size": 123}
    shape = dry_run_file(entry, "deadbeef")
    assert (shape.filename, shape.file_size, shape.is_cached, shape.will_download, shape.commit_hash) == (
        "model.safetensors", 123, False, True, "deadbeef",
    )
