from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

import app.main as main


def test_status_is_private_and_read_only(client, sign_in, monkeypatch):
    monkeypatch.setattr(main, "settings", replace(
        main.settings,
        hub_enabled=True, hub_providers="hf, modelscope, unknown",
        audit_log_enabled=True, audit_log_stdout=True, audit_retention_days=42,
        max_concurrent_downloads=3, hf_token="private-test-value",
        database_url="private-test-value", s3_secret_access_key="private-test-value",
    ))
    response = client.get("/api/admin/status")
    assert response.status_code == 200
    status = response.json()
    assert status["hub"] == {"enabled": True, "providers": ["Hugging Face", "ModelScope"]}
    assert status["audit"] == {"enabled": True, "stdout": True, "retention_days": 42}
    assert status["downloads"]["concurrent"] == 3
    assert status["database_connected"]
    assert status["auth"]["secure_cookies"] is False
    assert "private-test-value" not in response.text
    assert client.post("/api/admin/status", headers={"X-CSRF-Token": sign_in}).status_code == 405
    health = client.get("/api/health").json()
    assert "audit" not in health
    assert "runtime_target_count" not in health
    assert "runtime_api_token_configured" not in health


@pytest.mark.parametrize("role", ["viewer", "member"])
def test_server_status_requires_settings_admin(client, sign_in, role):
    other = TestClient(main.app)
    assert other.get("/api/admin/status").status_code == 401
    login = {"username": "reader", "password": "longenough1"}
    created = client.post(
        "/api/users", headers={"X-CSRF-Token": sign_in},
        json={**login, "role": role, "display_name": "Reader"},
    )
    assert created.status_code == 201
    assert other.post("/api/auth/login", json=login).status_code == 200
    assert other.get("/api/admin/status").status_code == 403

    # Delegated server access does not grant access to individual audit decisions.
    headers = {"X-CSRF-Token": sign_in}
    group = client.post(
        "/api/admin/groups", headers=headers,
        json={"name": "Operators", "atoms": ["settings:admin"]},
    )
    assert group.status_code == 201
    added = client.post(
        f"/api/admin/groups/{group.json()['id']}/members", headers=headers,
        json={"user_id": created.json()["id"]},
    )
    assert added.status_code == 201
    assert other.get("/api/admin/status").status_code == 200
    assert other.get("/api/admin/audit-events").status_code == 403


def test_disabled_audit_has_no_active_stdout_mirror(client, sign_in, monkeypatch):
    monkeypatch.setattr(main, "settings", replace(
        main.settings, audit_log_enabled=False, audit_log_stdout=True, hub_enabled=False,
    ))
    status = client.get("/api/admin/status").json()
    assert status["hub"]["enabled"] is False
    assert status["audit"]["stdout"] is False
