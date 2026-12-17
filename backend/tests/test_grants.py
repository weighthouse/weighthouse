"""Uploaded-repository grants: existence hiding, grant flow, purges."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.parametrize("client", ["sqlite", "postgresql"], indirect=True)


@pytest.fixture()
def seeded_upload(client, sign_in):
    """Owner session plus one private finalized upload 'keeper/private-hand'."""
    import app.main as main_module
    from app.manifests import write_manifest

    storage = Path(main_module.settings.model_storage)
    repo_id = "keeper/private-hand"
    root = storage / "user-upload" / repo_id
    root.mkdir(parents=True, exist_ok=True)
    (root / "model.safetensors").write_bytes(b"w" * 100)
    owner_id = main_module.database.list_users()[0]["id"]
    write_manifest(
        root,
        {
            "status": "complete",
            "schema_version": 2,
            "repo_id": repo_id,
            "owner_id": owner_id,
            "source": "user-upload",
            "revision": "main",
            "sha": "sha-x",
            "total_bytes": 100,
            "file_count": 1,
        },
    )
    client.post(
        "/api/users",
        json={"username": "member", "display_name": "Member", "password": "longenough1"},
        headers={"X-CSRF-Token": sign_in},
    )
    client.post(
        "/api/users",
        json={
            "username": "reader",
            "display_name": "Reader",
            "password": "longenough1",
            "role": "viewer",
        },
        headers={"X-CSRF-Token": sign_in},
    )
    moment = datetime.now(timezone.utc).isoformat(timespec="seconds")
    main_module.database.upsert_local_model(
        {
            "repo_id": repo_id,
            "relative_path": f"user-upload/{repo_id}",
            "size_bytes": 100,
            "file_count": 1,
            "modified_at": moment,
            "downloaded_at": moment,
            "revision": "main",
            "sha": "sha-x",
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
    main_module.database.create_owned_repository(
        {
            "id": "repo-1",
            "owner_id": main_module.database.list_users()[0]["id"],
            "repo_id": repo_id,
            "description": "private",
            "visibility": "private",
            "status": "ready",
            "created_at": moment,
            "updated_at": moment,
        }
    )

    member = TestClient(main_module.app)
    member_signin = member.post(
        "/api/auth/login", json={"username": "member", "password": "longenough1"}
    ).json()
    reader = TestClient(main_module.app)
    reader_signin = reader.post(
        "/api/auth/login", json={"username": "reader", "password": "longenough1"}
    ).json()
    return {
        "module": main_module,
        "repo_id": repo_id,
        "member": (member, member_signin["csrf_token"]),
        "reader": (reader, reader_signin["csrf_token"]),
        "member_id": next(u["id"] for u in main_module.database.list_users() if u["username"] == "member"),
        "reader_id": next(u["id"] for u in main_module.database.list_users() if u["username"] == "reader"),
    }


def _grant(client, csrf, repo_id, principal_type, principal_id, atoms):
    return client.post(
        f"/api/uploads/repositories/grants?repo_id={repo_id}",
        json={"principal_type": principal_type, "principal_id": principal_id, "atoms": atoms},
        headers={"X-CSRF-Token": csrf},
    )


def test_private_upload_is_hidden_without_a_grant(client, sign_in, seeded_upload):
    member, csrf = seeded_upload["member"]
    repo_id = seeded_upload["repo_id"]

    listing = member.get("/api/local-models")
    assert all(row["repo_id"] != repo_id for row in listing.json()["items"])

    assert member.get(f"/api/local-models/{repo_id}").status_code == 404
    assert member.get(f"/api/local-models/{repo_id}/notes").status_code == 404
    assert client.get(f"/api/uploads/repositories/grants?repo_id={repo_id}").status_code == 200


def test_repo_read_grant_reveals_the_upload(client, sign_in, seeded_upload):
    member, csrf = seeded_upload["member"]
    repo_id = seeded_upload["repo_id"]

    granted = _grant(client, sign_in, repo_id, "user", seeded_upload["member_id"], ["repo:read"])
    assert granted.status_code == 201

    listing = member.get("/api/local-models")
    assert any(row["repo_id"] == repo_id for row in listing.json()["items"])
    assert member.get(f"/api/local-models/{repo_id}").status_code == 200
    assert member.get(f"/api/local-models/{repo_id}/notes").status_code == 200


def test_revoking_removes_visibility(client, sign_in, seeded_upload):
    member, csrf = seeded_upload["member"]
    repo_id = seeded_upload["repo_id"]

    _grant(client, sign_in, repo_id, "user", seeded_upload["member_id"], ["repo:read"])
    revoked = client.delete(
        f"/api/uploads/repositories/grants?repo_id={repo_id}&principal_type=user&principal_id={seeded_upload['member_id']}&atom=repo:read",
        headers={"X-CSRF-Token": sign_in},
    )
    assert revoked.status_code == 200
    assert member.get(f"/api/local-models/{repo_id}").status_code == 404


def test_group_grant_reveals_to_every_member(client, sign_in, seeded_upload):
    member, csrf = seeded_upload["member"]
    repo_id = seeded_upload["repo_id"]

    group = client.post(
        "/api/admin/groups",
        json={"name": "upload-readers", "description": "", "atoms": []},
        headers={"X-CSRF-Token": sign_in},
    ).json()
    users = client.get("/api/users").json()["items"]
    member_id = next(item["id"] for item in users if item["username"] == "member")
    client.post(
        f"/api/admin/groups/{group['id']}/members",
        json={"user_id": member_id},
        headers={"X-CSRF-Token": sign_in},
    )
    grant = _grant(client, sign_in, repo_id, "group", group["id"], ["repo:read"])
    assert grant.status_code == 201
    assert member.get(f"/api/local-models/{repo_id}").status_code == 200
    removed = client.delete(
        f"/api/admin/groups/{group['id']}/members/{member_id}",
        headers={"X-CSRF-Token": sign_in},
    )
    assert removed.is_success
    assert member.get(f"/api/local-models/{repo_id}").status_code == 404


def test_repo_delete_grant_allows_deletion(client, sign_in, seeded_upload):
    member, csrf = seeded_upload["member"]
    repo_id = seeded_upload["repo_id"]

    _grant(client, sign_in, repo_id, "user", seeded_upload["member_id"], ["repo:delete"])
    deleted = member.request(
        "DELETE",
        f"/api/uploads/repositories?repo_id={repo_id}",
        json={"confirmation": repo_id},
        headers={"X-CSRF-Token": csrf},
    )
    assert deleted.status_code == 200


def test_stranger_cannot_read_grants(client, sign_in, seeded_upload):
    member, csrf = seeded_upload["member"]
    repo_id = seeded_upload["repo_id"]

    assert member.get(f"/api/uploads/repositories/grants?repo_id={repo_id}").status_code == 404

    _grant(client, sign_in, repo_id, "user", seeded_upload["member_id"], ["repo:admin"])
    listed = member.get(f"/api/uploads/repositories/grants?repo_id={repo_id}")
    assert listed.status_code == 200


def test_repo_deletion_purges_grants(client, sign_in, seeded_upload):
    import app.main as main_module

    repo_id = seeded_upload["repo_id"]
    _grant(client, sign_in, repo_id, "user", seeded_upload["member_id"], ["repo:read"])
    owner = main_module.database.list_users()[0]
    main_module.database.delete_owned_repository(repo_id, owner["id"])
    with main_module.database.connect() as connection:
        rows = connection.execute(
            "SELECT COUNT(*) AS n FROM repo_grants WHERE repo_id = ?", (repo_id,)
        ).fetchone()
    assert rows["n"] == 0


def test_agent_repo_checks_keep_acting_key_and_request_id(client, sign_in, seeded_upload, monkeypatch):
    from dataclasses import replace

    main = seeded_upload["module"]
    monkeypatch.setattr(main, "settings", replace(main.settings, hub_enabled=True, audit_log_enabled=True))
    repo = seeded_upload["repo_id"]
    member_id = seeded_upload["member_id"]
    assert _grant(client, sign_in, repo, "user", member_id, ["repo:read"]).status_code == 201
    key = client.post("/api/agent-keys", headers={"X-CSRF-Token": sign_in}, json={
        "name": "worker", "scopes": ["hub:pull", "mutate"], "user_id": member_id
    }).json()
    headers = {"Authorization": f"Bearer {key['key']}"}
    assert client.get(f"/{repo}/resolve/main/model.safetensors", headers=headers).status_code == 404
    denied = client.post("/api/mcp", headers=headers, json={
        "jsonrpc": "2.0", "method": "tools/call", "id": 2,
        "params": {"name": "delete_copy", "arguments": {
            "source": "user-upload", "repo_id": repo, "confirmation": repo,
        }},
    })
    assert denied.json()["result"]["isError"]
    assert main.database.get_local_model(repo, source="user-upload")
    with main.database.connect() as connection:
        rows = connection.execute(
            "SELECT * FROM audit_events WHERE principal_kind = 'agent' ORDER BY seq"
        ).fetchall()
    assert [(r["action"], r["outcome"]) for r in rows] == [
        ("hub:pull", "allow"), ("repo:read", "allow"), ("repo:download", "deny"),
        ("repo:delete", "deny"), ("mcp:delete_copy", "deny"),
    ]
    assert all(r["principal_id"] == key["record"]["id"] and r["request_id"] for r in rows)
    assert len({r["request_id"] for r in rows[:3]}) == len({r["request_id"] for r in rows[3:]}) == 1
