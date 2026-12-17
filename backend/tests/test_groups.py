"""Groups: CRUD, validation, IdP read-only membership, atom union math."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.parametrize("client", ["sqlite", "postgresql"], indirect=True)


def _member_client(client, sign_in, username="member", role=None):
    payload = {"username": username, "display_name": username.title(), "password": "longenough1"}
    if role:
        payload["role"] = role
    assert client.post(
        "/api/users", json=payload, headers={"X-CSRF-Token": sign_in}
    ).status_code == 201
    import app.main as main_module

    fresh = TestClient(main_module.app)
    signed = fresh.post("/api/auth/login", json={"username": username, "password": "longenough1"})
    return fresh, signed.json()["csrf_token"]


def _create(client, csrf, name="eng", atoms=(), description=""):
    response = client.post(
        "/api/admin/groups",
        json={"name": name, "description": description, "atoms": list(atoms)},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_group_crud_round_trip(client, sign_in):
    group = _create(client, sign_in, name="engineering", atoms=["models:download"], description="Eng team")
    assert group["origin"] == "local"
    assert group["atoms"] == ["models:download"]

    listing = client.get("/api/admin/groups")
    assert [item["name"] for item in listing.json()["items"]] == ["engineering"]

    updated = client.patch(
        f"/api/admin/groups/{group['id']}",
        json={"name": "platform", "description": "", "atoms": ["models:download", "notes:write"]},
        headers={"X-CSRF-Token": sign_in},
    )
    assert updated.status_code == 200
    assert updated.json()["atoms"] == ["models:download", "notes:write"]

    assert client.delete(
        f"/api/admin/groups/{group['id']}", headers={"X-CSRF-Token": sign_in}
    ).status_code == 200
    assert client.get("/api/admin/groups").json()["items"] == []


def test_group_validation_rejects_repo_atoms(client, sign_in):
    refused = client.post(
        "/api/admin/groups",
        json={"name": "sneaky", "atoms": ["repo:admin"]},
        headers={"X-CSRF-Token": sign_in},
    )
    assert refused.status_code == 400
    assert "per-repository" in refused.json()["detail"]


def test_group_validation(client, sign_in):
    bad_atom = client.post(
        "/api/admin/groups",
        json={"name": "nope", "atoms": ["bogus:atom"]},
        headers={"X-CSRF-Token": sign_in},
    )
    assert bad_atom.status_code == 400

    dup_atom = client.post(
        "/api/admin/groups",
        json={"name": "nope", "atoms": ["models:read", "models:read"]},
        headers={"X-CSRF-Token": sign_in},
    )
    assert dup_atom.status_code == 400

    _create(client, sign_in, name="taken")
    dup = client.post(
        "/api/admin/groups",
        json={"name": "TAKEN"},
        headers={"X-CSRF-Token": sign_in},
    )
    assert dup.status_code == 409


def test_existing_group_with_retired_permission_remains_editable(client, sign_in):
    import app.main as main_module

    member, _ = _member_client(client, sign_in, role="viewer")
    user = member.get("/api/auth/status").json()["user"]
    group = _create(client, sign_in, atoms=["models:download"])
    main_module.database.add_group_member(group["id"], user["id"])
    with main_module.database.connect() as connection:
        connection.execute(
            "INSERT INTO group_atoms (group_id, atom) VALUES (?, ?)",
            (group["id"], "runtime:write"),
        )

    exposed = client.get("/api/admin/groups").json()["items"][0]
    assert exposed["atoms"] == ["models:download"]
    assert "runtime:write" not in client.get("/api/admin/atoms").json()["items"]
    assert member.get("/api/me/atoms").json()["atoms"] == ["models:download", "models:read"]
    updated = client.patch(
        f"/api/admin/groups/{group['id']}",
        json={"name": "Lab", "description": "", "atoms": exposed["atoms"]},
        headers={"X-CSRF-Token": sign_in},
    )
    assert updated.status_code == 200
    assert updated.json()["member_ids"] == [user["id"]]


def test_group_union_grants_atoms_to_members(client, sign_in):
    member, csrf = _member_client(client, sign_in)
    before = client.get("/api/me/atoms") if False else member.get("/api/me/atoms")
    assert "keys:admin" not in before.json()["atoms"]

    denied = member.get("/api/agent-keys")
    assert denied.status_code == 403

    group = _create(client, sign_in, name="keymasters", atoms=["keys:admin"])
    users = client.get("/api/users", headers={"X-CSRF-Token": sign_in}).json()["items"]
    member_id = next(item["id"] for item in users if item["username"] == "member")
    added = client.post(
        f"/api/admin/groups/{group['id']}/members",
        json={"user_id": member_id},
        headers={"X-CSRF-Token": sign_in},
    )
    assert added.status_code == 201

    after = member.get("/api/me/atoms")
    assert "keys:admin" in after.json()["atoms"]
    allowed = member.get("/api/agent-keys")
    assert allowed.status_code == 200


def _delegate(client, csrf, reader, *atoms):
    group = _create(client, csrf, atoms=list(atoms))
    reader_id = reader.get("/api/users").json()["items"][0]["id"]
    path = f"/api/admin/groups/{group['id']}/members"
    added = client.post(path, json={"user_id": reader_id}, headers={"X-CSRF-Token": csrf})
    assert added.status_code == 201, added.text
    return f"{path}/{reader_id}"


@pytest.mark.parametrize("permission", ["keys:admin", "users:admin"])
def test_delegated_management_stays_separate(client, sign_in, permission):
    reader, _ = _member_client(client, sign_in, role="viewer")
    membership = _delegate(client, sign_in, reader, permission)
    directory = reader.get("/api/users").json()["items"]
    assert len(directory) == (2 if permission == "users:admin" else 1)
    assert reader.get("/api/admin/groups").status_code == (200 if permission == "users:admin" else 403)
    assert reader.get("/api/agent-keys").status_code == (200 if permission == "keys:admin" else 403)
    assert client.delete(membership, headers={"X-CSRF-Token": sign_in}).is_success
    assert len(reader.get("/api/users").json()["items"]) == 1
    assert reader.get("/api/admin/groups").status_code == 403
    assert reader.get("/api/agent-keys").status_code == 403


def _call(reader, headers, name, args=None):
    response = reader.post("/api/mcp", headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": args or {}},
    })
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_viewer_queue_permission_follows_membership_across_rest_and_mcp(client, sign_in, monkeypatch):
    import app.main as main

    queued = []

    def queue(repo, *args, **kwargs):
        queued.append(repo)
        return {"id": "test-job"}

    monkeypatch.setattr(main.downloads, "queue", queue)
    reader, csrf = _member_client(client, sign_in, username="reader", role="viewer")
    headers = {"X-CSRF-Token": csrf}
    payload = {"repo_id": "acme/tiny", "watch": False}

    assert reader.post("/api/mcp", json={}).status_code == 403
    assert "structuredContent" in _call(reader, headers, "library_list")
    assert reader.post("/api/downloads", json=payload, headers=headers).status_code == 403
    assert _call(reader, headers, "queue_download", payload)["isError"]
    assert not queued

    reader_id = reader.get("/api/users").json()["items"][0]["id"]
    membership = _delegate(client, sign_in, reader, "models:download")
    assert reader.post("/api/downloads", json=payload, headers=headers).status_code == 202
    assert _call(reader, headers, "queue_download", payload)["structuredContent"]["status"] == "queued"

    # Bearer authority stays independent of both the owner and a concurrent session.
    key = client.post("/api/agent-keys", headers={"X-CSRF-Token": sign_in}, json={
        "name": "read-only", "scopes": ["read"], "user_id": reader_id,
    }).json()
    bearer = {"Authorization": f"Bearer {key['key']}"}
    denied = _call(reader, bearer, "queue_download", payload)
    assert denied["isError"] and "'queue'" in denied["content"][0]["text"]
    assert client.delete(membership, headers={"X-CSRF-Token": sign_in}).is_success
    assert reader.post("/api/downloads", json=payload, headers=headers).status_code == 403
    assert _call(reader, headers, "queue_download", payload)["isError"]
    assert queued == ["acme/tiny", "acme/tiny"]


@pytest.mark.parametrize("allowed", ["library:move", "library:delete", "library:scan", "notes:write"])
def test_mcp_session_checks_individual_permissions(client, sign_in, monkeypatch, allowed):
    from app.mcp_server import TOOL_HANDLERS

    reader, csrf = _member_client(client, sign_in, role="viewer")
    _delegate(client, sign_in, reader, allowed)
    for tool, permission in {
        "move_copy": "library:move",
        "delete_files": "library:delete",
        "delete_copy": "library:delete",
        "rescan_storage": "library:scan",
    }.items():
        monkeypatch.setitem(TOOL_HANDLERS, tool, lambda *_: {"called": True})
        result = _call(reader, {"X-CSRF-Token": csrf}, tool)
        if permission == allowed:
            assert result["structuredContent"] == {"called": True}
        else:
            assert result["isError"] and permission in result["content"][0]["text"]


def test_idp_origin_membership_is_read_only(client, sign_in):
    import app.main as main_module

    group = _create(client, sign_in, name="sso-eng", atoms=["models:download"])
    with main_module.database._write_lock, main_module.database.connect() as connection:
        connection.execute(
            "UPDATE groups SET origin = 'idp', external_key = 'entra:eng-object-id' WHERE id = ?",
            (group["id"],),
        )
    users = client.get("/api/users").json()["items"]
    member_id = next(item["id"] for item in users if item["username"] == "keeper")
    refused = client.post(
        f"/api/admin/groups/{group['id']}/members",
        json={"user_id": member_id},
        headers={"X-CSRF-Token": sign_in},
    )
    assert refused.status_code == 409
    assert "identity provider" in refused.json()["detail"]


def test_members_cannot_manage_groups(client, sign_in):
    member, csrf = _member_client(client, sign_in)
    assert member.get("/api/admin/groups").status_code == 403
    assert member.post(
        "/api/admin/groups",
        json={"name": "nope"},
        headers={"X-CSRF-Token": csrf},
    ).status_code == 403
