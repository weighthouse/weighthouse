"""The route x role contract, one face of the whole refactor.

For every converted route: anonymous is refused, a member and an admin
pass the doors (whatever happens behind them), a viewer holds exactly
the preset, and member-forbidden admin surfaces refuse. Assertions are
deliberately about the doors, not the handlers.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def _client_for(username: str, password: str = "longenough1"):
    import app.main as main_module

    client = TestClient(main_module.app)
    signed = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert signed.status_code == 200, signed.text
    return client, signed.json()["csrf_token"]


@pytest.fixture()
def actors(client, sign_in):
    """Owner session in `client`; member and viewer sessions beside it."""
    assert client.post(
        "/api/users",
        json={"username": "member", "display_name": "Member", "password": "longenough1"},
        headers={"X-CSRF-Token": sign_in},
    ).status_code == 201
    assert client.post(
        "/api/users",
        json={
            "username": "reader",
            "display_name": "Reader",
            "password": "longenough1",
            "role": "viewer",
        },
        headers={"X-CSRF-Token": sign_in},
    ).status_code == 201

    member, member_csrf = _client_for("member")
    reader, reader_csrf = _client_for("reader")
    return {
        "member": (member, member_csrf),
        "reader": (reader, reader_csrf),
        "owner": (client, sign_in),
    }


# (method, path, body, atom family)
DOORS = [
    # reads: everyone signed in holds models:read except where marked
    ("GET", "/api/downloads", None, "read"),
    ("GET", "/api/local-models", None, "read"),
    ("GET", "/api/local-models/acme/ghost-repo", None, "read"),
    ("GET", "/api/local-models/acme/ghost-repo/card", None, "read"),
    ("GET", "/api/local-models/acme/ghost-repo/deletion", None, "read"),
    ("GET", "/api/local-models/acme/ghost-repo/notes", None, "read"),
    ("GET", "/api/local-models/acme/ghost-repo/updates", None, "read"),
    ("GET", "/api/local-models/acme/ghost-repo/verify", None, "read"),
    ("GET", "/api/locations", None, "read"),
    ("GET", "/api/hub/models", None, "read"),
    # downloads: member+ and owner hold it; viewer does not
    ("POST", "/api/downloads", {"repo_id": "acme/ghost-repo"}, "download"),
    ("POST", "/api/downloads/clear", {}, "download"),
    ("POST", "/api/downloads/pause-all", {}, "download"),
    ("POST", "/api/downloads/resume-all", {}, "download"),
    ("POST", "/api/downloads/dl-1/cancel", {}, "download"),
    ("POST", "/api/downloads/dl-1/pause", {}, "download"),
    ("POST", "/api/downloads/dl-1/resume", {}, "download"),
    ("POST", "/api/downloads/dl-1/restart", {}, "download"),
    ("POST", "/api/downloads/dl-1/move-to-front", {}, "download"),
    ("DELETE", "/api/downloads/dl-1", None, "download"),
    ("POST", "/api/local-models/acme/ghost-repo/updates/apply", {"paths": ["model.zip"]}, "download"),
    ("POST", "/api/local-models/acme/ghost-repo/restore", {}, "download"),
    ("POST", "/api/watches", {"repo_id": "acme/ghost-repo"}, "download"),
    ("POST", "/api/watches/check", {}, "download"),
    ("DELETE", "/api/watches/acme/ghost-repo", None, "download"),
    # library mutations
    ("POST", "/api/local-models/scan", {}, "scan"),
    ("DELETE", "/api/local-models/acme/ghost-repo", None, "delete"),
    ("DELETE", "/api/local-models/acme/ghost-repo/cache", None, "delete"),
    ("POST", "/api/local-models/acme/ghost-repo/deletion/files", {"paths": ["model.safetensors"]}, "delete"),
    ("POST", "/api/local-models/acme/ghost-repo/moves", {"target_location": "secondary"}, "move"),
    # notes
    ("POST", "/api/local-models/acme/ghost-repo/notes", {"body": "hello"}, "notes"),
    ("PATCH", "/api/local-models/acme/ghost-repo/notes/n-1", {"body": "x"}, "notes"),
    ("DELETE", "/api/local-models/acme/ghost-repo/notes/n-1", None, "notes"),
    ("POST", "/api/local-models/acme/ghost-repo/notes/n-1/pin", {"pinned": True}, "notes"),
    ("POST", "/api/local-models/acme/ghost-repo/notes/n-1/share", {"shared": True}, "notes"),
    # uploads
    ("POST", "/api/uploads/repositories", {"slug": "policy-test", "description": ""}, "uploads:create"),
    ("PUT", "/api/uploads/repositories/files", None, "uploads:create"),
    ("POST", "/api/uploads/repositories/finalize", None, "uploads:create"),
    ("PATCH", "/api/uploads/repositories", {"description": "x", "visibility": "private"}, "uploads:manage"),
    ("DELETE", "/api/uploads/repositories", {"confirmation": "keeper/policy-test"}, "uploads:manage"),
]


@pytest.mark.parametrize("method,path,body,family", DOORS)
def test_anonymous_is_refused_everywhere(actors, method, path, body, family):
    import app.main as main_module

    stranger = TestClient(main_module.app)
    kwargs = {"json": body} if body is not None else {}
    response = stranger.request(method, path, **kwargs)
    assert response.status_code == 401


@pytest.mark.parametrize("method,path,body,family", DOORS)
def test_viewer_holds_exactly_the_preset(actors, method, path, body, family):
    client, csrf = actors["reader"]
    headers = {"X-CSRF-Token": csrf} if method not in ("GET", "HEAD") else {}
    kwargs = {"json": body} if body is not None else {}
    if body is not None:
        kwargs["headers"] = headers
    elif headers:
        kwargs["headers"] = headers
    response = client.request(method, path, **kwargs)
    if family == "read":
        assert response.status_code not in (401, 403, 428)
    else:
        assert response.status_code == 403


@pytest.mark.parametrize("method,path,body,family", DOORS)
def test_member_passes_the_doors(actors, method, path, body, family):
    client, csrf = actors["member"]
    headers = {"X-CSRF-Token": csrf} if method not in ("GET", "HEAD") else {}
    kwargs = {"json": body} if body is not None else {}
    if headers:
        kwargs["headers"] = headers
    response = client.request(method, path, **kwargs)
    assert response.status_code not in (401, 403, 428)


@pytest.mark.parametrize("method,path,body,family", DOORS)
def test_owner_passes_the_doors(actors, method, path, body, family):
    client, csrf = actors["owner"]
    headers = {"X-CSRF-Token": csrf} if method not in ("GET", "HEAD") else {}
    kwargs = {"json": body} if body is not None else {}
    if headers:
        kwargs["headers"] = headers
    response = client.request(method, path, **kwargs)
    assert response.status_code not in (401, 403, 428)


ADMIN_ONLY = [
    ("POST", "/api/users", {"username": "x", "display_name": "x", "password": "longenough1"}),
    ("GET", "/api/agent-keys", None),
    ("POST", "/api/agent-keys", {"name": "k", "scopes": ["read"]}),
    ("DELETE", "/api/agent-keys/some-id", None),
    ("GET", "/api/agent-keys/some-id/events", None),
    ("DELETE", "/api/agent-keys/some-id/purge", None),
]


@pytest.mark.parametrize("method,path,body", ADMIN_ONLY)
def test_member_cannot_reach_admin_surfaces(actors, method, path, body):
    client, csrf = actors["member"]
    headers = {"X-CSRF-Token": csrf} if method not in ("GET", "HEAD") else {}
    kwargs = {"json": body} if body is not None else {}
    if headers:
        kwargs["headers"] = headers
    response = client.request(method, path, **kwargs)
    assert response.status_code == 403


SELF_SERVICE = [
    ("PATCH", "/api/account/password", {"current_password": "longenough1", "new_password": "longenough2"}),
    ("PUT", "/api/preferences", {}),
    ("POST", "/api/saved-models", {"repo_id": "acme/tiny"}),
    ("DELETE", "/api/saved-models/acme/tiny", None),
    ("POST", "/api/collections", {"name": "policy"}),
    ("POST", "/api/watches/acme/ghost-repo/seen", {}),
]


@pytest.mark.parametrize("method,path,body", SELF_SERVICE)
def test_viewer_keeps_self_service(actors, method, path, body):
    client, csrf = actors["reader"]
    headers = {"X-CSRF-Token": csrf} if method not in ("GET", "HEAD") else {}
    kwargs = {"json": body} if body is not None else {}
    if headers:
        kwargs["headers"] = headers
    response = client.request(method, path, **kwargs)
    assert response.status_code not in (401, 403, 428)
