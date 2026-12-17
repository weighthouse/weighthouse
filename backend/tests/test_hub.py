"""The Hub: off by default, served read surface, 404-shaped denies."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.manifests import write_manifest


def _flip(enabled: bool = True, providers: str = "hf,modelscope", audit: bool | None = None):
    settings = main_module.settings
    saved = (settings.hub_enabled, settings.hub_providers, settings.audit_log_enabled)
    object.__setattr__(settings, "hub_enabled", enabled)
    object.__setattr__(settings, "hub_providers", providers)
    if audit is not None:
        object.__setattr__(settings, "audit_log_enabled", audit)
    return saved


def _restore(saved) -> None:
    settings = main_module.settings
    object.__setattr__(settings, "hub_enabled", saved[0])
    object.__setattr__(settings, "hub_providers", saved[1])
    object.__setattr__(settings, "audit_log_enabled", saved[2])


@pytest.fixture()
def seeded_copy(client, sign_in):
    storage = Path(main_module.settings.model_storage)
    repo_id = "acme/test-copy"
    root = storage / "huggingface" / repo_id
    (root).mkdir(parents=True, exist_ok=True)
    (root / "model.safetensors").write_bytes(b"W" * 1000)
    (root / "config.json").write_text('{"architectures": ["X"]}')
    write_manifest(
        root,
        {
            "status": "complete",
            "schema_version": 2,
            "repo_id": repo_id,
            "revision": "main",
            "sha": "sha-acme",
            "total_bytes": 1020,
            "file_count": 2,
        },
    )
    moment = datetime.now(timezone.utc).isoformat(timespec="seconds")
    main_module.database.upsert_local_model(
        {
            "repo_id": repo_id,
            "relative_path": f"huggingface/{repo_id}",
            "size_bytes": 1020,
            "file_count": 2,
            "modified_at": moment,
            "downloaded_at": moment,
            "revision": "main",
            "sha": "sha-acme",
            "pipeline_tag": "text-generation",
            "library_name": "transformers",
            "license": "apache-2.0",
            "tags_json": '["test"]',
            "config_json": "{}",
            "source_url": None,
            "managed": 1,
            "storage_backend": "filesystem",
            "cached": 1,
            "remote_uri": None,
            "location": "primary",
            "source": "huggingface",
        }
    )
    return repo_id


def test_hub_is_invisible_when_disabled(client):
    assert client.get("/api/models").status_code == 404
    assert client.get("/openapi/v1/models").status_code == 404
    assert client.get("/acme/x/resolve/main/model.safetensors").status_code == 404


def test_anonymous_gets_401_when_enabled(client):
    saved = _flip(True)
    try:
        assert client.get("/api/models").status_code == 401
        assert client.get("/openapi/v1/models").status_code == 401
        assert client.get("/acme/test-copy/resolve/main/model.safetensors").status_code == 401
    finally:
        _restore(saved)


def test_member_read_and_resolve_flow(client, sign_in, seeded_copy):
    saved = _flip(True)
    try:
        listing = client.get("/api/models")
        assert listing.status_code == 200
        assert any(item["modelId"] == "acme/test-copy" for item in listing.json())

        detail = client.get("/api/models/acme/test-copy")
        assert detail.status_code == 200
        payload = detail.json()
        assert payload["sha"] == "sha-acme"
        assert {sibling["rfilename"] for sibling in payload["siblings"]} == {
            "model.safetensors",
            "config.json",
        }

        tree = client.get("/api/models/acme/test-copy/tree/main")
        assert [entry["path"] for entry in tree.json()] == ["config.json", "model.safetensors"]

        put = client.post(
            "/api/users",
            json={"username": "member", "display_name": "Member", "password": "longenough1"},
            headers={"X-CSRF-Token": sign_in},
        )
        assert put.status_code == 201
        member = TestClient(main_module.app)
        member.post("/api/auth/login", json={"username": "member", "password": "longenough1"})

        pulled = member.get("/acme/test-copy/resolve/main/model.safetensors")
        assert pulled.status_code == 200
        assert pulled.content == b"W" * 1000
        assert pulled.headers["accept-ranges"] == "bytes"
        assert pulled.headers["etag"] == '"sha-acme"'

        ranged = member.get(
            "/acme/test-copy/resolve/main/model.safetensors", headers={"Range": "bytes=0-99"}
        )
        assert ranged.status_code == 206
        assert ranged.headers["content-range"] == "bytes 0-99/1000"
        assert len(ranged.content) == 100

        manifest = member.get("/acme/test-copy/resolve/main/.modelmanifest.json")
        assert manifest.status_code == 404
        suffix = member.get(
            "/acme/test-copy/resolve/main/model.safetensors", headers={"Range": "bytes=-10"}
        )
        assert suffix.status_code == 206
        assert suffix.headers["content-range"] == "bytes 990-999/1000"

        bad = member.get(
            "/acme/test-copy/resolve/main/model.safetensors", headers={"Range": "bytes=900-100"}
        )
        assert bad.status_code == 416

        missing = member.get("/acme/test-copy/resolve/main/does-not-exist.bin")
        assert missing.status_code == 404
    finally:
        _restore(saved)


def test_viewer_needs_individual_hub_permissions(client, sign_in, seeded_copy):
    saved = _flip(True)
    try:
        client.post(
            "/api/users",
            json={"username": "reader", "display_name": "Reader", "password": "longenough1", "role": "viewer"},
            headers={"X-CSRF-Token": sign_in},
        )
        reader = TestClient(main_module.app)
        reader.post("/api/auth/login", json={"username": "reader", "password": "longenough1"})
        path = "/acme/test-copy/resolve/main/model.safetensors"
        assert reader.get("/api/models").status_code == 403
        assert reader.get(path).status_code == 403
        headers = {"X-CSRF-Token": sign_in}
        group = client.post("/api/admin/groups", headers=headers,
                            json={"name": "catalog", "atoms": ["hub:read"]}).json()
        user_id = reader.get("/api/users").json()["items"][0]["id"]
        members = f"/api/admin/groups/{group['id']}/members"
        assert client.post(members, headers=headers, json={"user_id": user_id}).status_code == 201
        assert reader.get("/api/models").status_code == 200
        assert reader.get(path).status_code == 403
        assert client.delete(f"{members}/{user_id}", headers=headers).is_success
        assert reader.get("/api/models").status_code == 403
    finally:
        _restore(saved)


def test_agent_key_scopes_are_the_hub_atoms(client, sign_in, seeded_copy):
    saved = _flip(True)
    try:
        created = client.post(
            "/api/agent-keys",
            json={"name": "hub-ci", "scopes": ["hub:read"]},
            headers={"X-CSRF-Token": sign_in},
        )
        assert created.status_code in (200, 201), created.text
        read_key = created.json()["key"]

        minted = client.post(
            "/api/agent-keys",
            json={"name": "hub-pull", "scopes": ["hub:pull"]},
            headers={"X-CSRF-Token": sign_in},
        ).json()
        pull_key = minted["key"]

        assert client.get("/api/models", headers={"Authorization": f"Bearer {read_key}"}).status_code == 200
        assert (
            client.get(
                "/acme/test-copy/resolve/main/model.safetensors",
                headers={"Authorization": f"Bearer {read_key}"},
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/acme/test-copy/resolve/main/model.safetensors",
                headers={"Authorization": f"Bearer {pull_key}"},
            ).status_code
            == 200
        )
    finally:
        _restore(saved)


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ms"


def _fixture(name):
    import json

    return json.loads((FIXTURES / name).read_text())


def test_ms_surface_matches_live_wire_format(client, sign_in, seeded_copy):
    saved = _flip(True)
    try:
        listing = client.get("/openapi/v1/models?page_number=1&page_size=5")
        assert listing.status_code == 200
        body = listing.json()
        data = body["data"]
        assert body["success"] is True
        assert data["total_count"] >= 1
        assert data["page_number"] == 1
        assert data["page_size"] == 5
        item = next(m for m in data["models"] if m["id"] == "acme/test-copy")
        fixture_item = _fixture("openapi-models-list.json")["data"]["models"][0]
        # Every field we emit must be a field the live service emits.
        assert set(item).issubset(set(fixture_item))
        assert set(item) == {
            "id", "display_name", "description", "downloads", "likes", "license",
            "tasks", "created_at", "last_modified", "file_size", "tags",
            "private", "gated",
        }

        detail = client.get("/openapi/v1/models/acme/test-copy")
        assert detail.status_code == 200
        detail_data = detail.json()["data"]
        fixture_detail = _fixture("openapi-model-detail.json")["data"]
        assert set(detail_data).issubset(set(fixture_detail) | {"readme"})
        assert detail_data["id"] == "acme/test-copy"
        assert detail_data["owner"] == "acme"
        assert detail_data["repo_name"] == "test-copy"
        assert detail_data["visibility"] == "public"

        files = client.get("/api/v1/models/acme/test-copy/repo/files?Revision=master&Recursive=true")
        assert files.status_code == 200
        legacy = files.json()
        assert legacy["Code"] == 200
        assert legacy["Success"] is True
        fixture_file = _fixture("api-v1-repo-files.json")["Data"]["Files"][0]
        for entry in legacy["Data"]["Files"]:
            assert set(entry).issubset(set(fixture_file))
        assert [entry["Path"] for entry in legacy["Data"]["Files"]] == [
            "config.json",
            "model.safetensors",
        ]
    finally:
        _restore(saved)


def test_ms_sdk_download_url_pattern_serves_bytes(client, sign_in, seeded_copy):
    # URL modelscope-hub constructs for a file download must work against us.
    from urllib.parse import quote_plus

    saved = _flip(True)
    try:
        url = (
            "/api/v1/models/acme/test-copy/repo"
            f"?Revision={quote_plus('master')}&FilePath={quote_plus('model.safetensors')}"
        )
        served = client.get(url)
        assert served.status_code == 200
        assert served.content == b"W" * 1000
        ranged = client.get(url, headers={"Range": "bytes=0-99"})
        assert ranged.status_code == 206
        assert len(ranged.content) == 100
    finally:
        _restore(saved)


def test_ms_provider_gate_is_independent(client, sign_in, seeded_copy):
    saved = _flip(True, providers="hf")
    try:
        assert client.get("/api/models").status_code == 200
        assert client.get("/openapi/v1/models").status_code == 404
        assert client.get("/api/v1/models/acme/test-copy/repo/files").status_code == 404
    finally:
        _restore(saved)
    saved = _flip(True, providers="modelscope")
    try:
        assert client.get("/api/models").status_code == 404
        assert client.get("/openapi/v1/models").status_code == 200
    finally:
        _restore(saved)


def test_hub_requests_audit_when_enabled(client, sign_in, seeded_copy):
    saved = _flip(True, audit=True)
    try:
        client.get("/api/models")
        client.get("/acme/test-copy/resolve/main/model.safetensors")
        with main_module.database.connect() as connection:
            rows = connection.execute(
                "SELECT action, outcome FROM audit_events WHERE action LIKE 'hub:%'"
            ).fetchall()
        assert {row["action"] for row in rows} >= {"hub:read", "hub:pull"}
        assert any(row["outcome"] == "allow" for row in rows)
    finally:
        _restore(saved)


def test_shared_upload_reads_but_bytes_need_repo_download(client, sign_in, seeded_copy):
    """Shared uploads: everyone sees them, nobody pulls bytes without a repo:download grant."""
    import app.main as main

    storage = Path(main_module.settings.model_storage)
    repo_id = "acme/shared-upload"
    root = storage / "user-upload" / repo_id
    root.mkdir(parents=True, exist_ok=True)
    (root / "config.json").write_text("{}")
    uploader_id = main.database.list_users()[0]["id"]
    write_manifest(
        root,
        {
            "status": "complete",
            "schema_version": 2,
            "repo_id": repo_id,
            "owner_id": uploader_id,
            "source": "user-upload",
            "revision": "main",
            "sha": "sha-up",
            "total_bytes": 2,
            "file_count": 1,
        },
    )
    moment = datetime.now(timezone.utc).isoformat(timespec="seconds")
    main.database.upsert_local_model(
        {
            "repo_id": repo_id,
            "relative_path": f"user-upload/{repo_id}",
            "size_bytes": 2,
            "file_count": 1,
            "modified_at": moment,
            "downloaded_at": moment,
            "revision": "main",
            "sha": "sha-up",
            "pipeline_tag": None,
            "library_name": None,
            "license": None,
            "tags_json": "[]",
            "config_json": "{}",
            "source_url": None,
            "managed": 1,
            "storage_backend": "filesystem",
            "cached": 1,
            "remote_uri": None,
            "location": "primary",
            "source": "user-upload",
        }
    )
    main.database.create_owned_repository(
        {
            "id": "up-repo-1",
            "owner_id": uploader_id,
            "repo_id": repo_id,
            "description": "shared",
            "visibility": "shared",
            "status": "ready",
            "created_at": moment,
            "updated_at": moment,
        }
    )
    saved = _flip(True)
    try:
        client.post(
            "/api/users",
            json={"username": "member", "display_name": "Member", "password": "longenough1"},
            headers={"X-CSRF-Token": sign_in},
        )
        member = TestClient(main_module.app)
        member.post("/api/auth/login", json={"username": "member", "password": "longenough1"})

        detail = member.get(f"/api/models/{repo_id}")
        assert detail.status_code == 200
        resolved = member.get(f"/{repo_id}/resolve/main/config.json")
        assert resolved.status_code == 404
    finally:
        _restore(saved)


def test_hub_agent_has_one_attributed_decision_per_gate_and_key_history(client, sign_in, seeded_copy):
    saved = _flip(True, audit=True)
    try:
        key = client.post("/api/agent-keys", headers={"X-CSRF-Token": sign_in},
                          json={"name": "reader", "scopes": ["hub:read"]}).json()
        auth = {"Authorization": f"Bearer {key['key']}"}
        key_id = key["record"]["id"]
        assert client.get("/api/models", headers=auth).status_code == 200
        assert client.get("/openapi/v1/models/acme/test-copy", headers=auth).status_code == 200
        assert client.get("/acme/test-copy/resolve/main/config.json", headers=auth).status_code == 403
        assert client.get("/api/models").status_code == 200
        with main_module.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM audit_events WHERE action LIKE 'hub:%' ORDER BY seq"
            ).fetchall()
        assert [(r["principal_kind"], r["outcome"]) for r in rows] == [
            ("agent", "allow"), ("agent", "allow"), ("agent", "deny"), ("user", "allow")
        ]
        assert all(r["principal_id"] == key_id and r["request_id"] for r in rows[:3])
        assert main_module.database.get_agent_key(key_id)["last_used_at"]
        trail = main_module.database.list_agent_key_events(key_id)
        assert sorted(r["status"] for r in trail) == [200, 200, 403]
    finally:
        _restore(saved)


def test_hub_does_not_claim_a_commit_for_a_partial_update(client, seeded_copy):
    saved = _flip(True)
    try:
        root = Path(main_module.settings.model_storage) / "huggingface" / seeded_copy
        write_manifest(root, {
            "status": "complete", "repo_id": seeded_copy, "partial_update": True,
            "sha": None, "revision": None, "update": {"from_sha": "old", "to_sha": "new"},
        })
        main_module.indexer.index_path(root)
        assert client.get(f"/api/models/{seeded_copy}").json()["sha"] is None
        response = client.head(f"/{seeded_copy}/resolve/main/model.safetensors")
        assert response.status_code == 200
        assert "X-Repo-Commit" not in response.headers
        assert response.headers["etag"] not in {'"old"', '"new"'}
    finally:
        _restore(saved)
