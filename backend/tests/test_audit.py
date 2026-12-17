"""The opt-in audit log: dark by default, chained when enabled."""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timedelta, timezone

import pytest

from app.audit import audit_event, audit_hash
from app.config import Settings
from app.database import Database
from app.rbac import principal_for_key, principal_for_user


def settings_with(**overrides) -> Settings:
    return dataclasses.replace(Settings(), **overrides)


def test_dark_by_default_writes_nothing(audit_target):
    database = Database(audit_target)
    database.initialize()
    audit_event(
        database,
        settings_with(),
        principal_kind="user",
        principal_id="u1",
        action="models:read",
        outcome="allow",
    )
    with database.connect() as connection:
        rows = connection.execute("SELECT COUNT(*) AS n FROM audit_events").fetchone()
    assert rows["n"] == 0


def test_stdout_matches_committed_decisions(audit_target, capsys):
    database = Database(audit_target)
    database.initialize()
    settings = settings_with(audit_log_enabled=True, audit_log_stdout=True)
    for outcome in ("allow", "deny"):
        audit_event(
            database, settings, principal_kind="agent", principal_id="key-1",
            action="hub:read", outcome=outcome, resource="acme/echo",
            reason=None if outcome == "allow" else "Denied\nsecond line",
            client_ip="192.0.2.7", request_id="req-1",
        )
    lines = capsys.readouterr().out.splitlines()
    with database.connect() as connection:
        rows = connection.execute("SELECT * FROM audit_events ORDER BY seq").fetchall()
    assert len(lines) == len(rows) == 2
    for line, row in zip(lines, rows):
        event = json.loads(line)
        assert event == {"event": "audit", **dict(row)}
        assert event["hash"] == audit_hash(event["prev_hash"], event)
    assert rows[1]["prev_hash"] == rows[0]["hash"]


@pytest.mark.parametrize("enabled,stdout", [(False, False), (False, True), (True, False)])
def test_stdout_requires_both_switches(audit_target, capsys, enabled, stdout):
    database = Database(audit_target)
    database.initialize()
    audit_event(
        database, settings_with(audit_log_enabled=enabled, audit_log_stdout=stdout),
        principal_kind="user", principal_id="u1", action="models:read", outcome="allow",
    )
    assert capsys.readouterr().out == ""


def _expired_event():
    return {
        "occurred_at": (datetime.now(timezone.utc) - timedelta(days=60)).isoformat(),
        "principal_kind": "user",
        "principal_id": "u1",
        "action": "models:read",
        "resource": None,
        "outcome": "allow",
        "reason": None,
        "client_ip": None,
        "request_id": None,
    }


def test_rolled_back_append_never_reaches_stdout(audit_target, capsys, monkeypatch):
    database = Database(audit_target)
    database.initialize()

    original = database.record_audit_event(_expired_event())
    prune = database._prune_audit_prefix

    def fail_prune(connection, cutoff):
        # Fail only after the insert, checkpoint update and delete have run.
        assert prune(connection, cutoff) == 1
        raise RuntimeError("rollback")

    monkeypatch.setattr(database, "_prune_audit_prefix", fail_prune)
    with pytest.raises(RuntimeError, match="rollback"):
        audit_event(
            database, settings_with(audit_log_enabled=True, audit_log_stdout=True, audit_retention_days=30),
            principal_kind="user", principal_id="u1", action="models:read", outcome="allow",
        )
    assert capsys.readouterr().out == ""
    with database.connect() as connection:
        rows = connection.execute("SELECT * FROM audit_events").fetchall()
        assert [dict(row) for row in rows] == [original]
        assert connection.execute("SELECT * FROM audit_checkpoint").fetchone() is None


@pytest.mark.parametrize("client", ["sqlite", "postgresql"], indirect=True)
def test_status_check_is_correlatable_in_ui_and_stdout(client, sign_in, monkeypatch, capsys):
    import app.main as main

    monkeypatch.setattr(main, "settings", dataclasses.replace(
        main.settings, audit_log_enabled=True, audit_log_stdout=True,
    ))
    assert client.get("/api/admin/status").json()["audit"]["stdout"] is True
    event = json.loads(capsys.readouterr().out)
    assert event["action"] == "settings:admin"
    assert event["resource"] == "/api/admin/status"
    assert event["request_id"] and event["client_ip"]
    rows = client.get("/api/admin/audit-events").json()["items"]
    row = next(r for r in rows if r["seq"] == event["seq"])
    assert {key: event[key] for key in row} == row


def test_hash_chain_links_events(audit_target):
    database = Database(audit_target)
    database.initialize()
    settings = settings_with(audit_log_enabled=True)
    for index in range(3):
        audit_event(
            database,
            settings,
            principal_kind="user",
            principal_id="u1",
            action="models:download",
            outcome="allow",
            resource=f"acme/repo-{index}",
        )
    with database.connect() as connection:
        rows = connection.execute(
            "SELECT seq, prev_hash, hash FROM audit_events ORDER BY seq"
        ).fetchall()
    assert rows[0]["prev_hash"] == "0" * 64
    for previous, current in zip(rows, rows[1:]):
        assert current["prev_hash"] == previous["hash"]
    digests = {row["hash"] for row in rows}
    assert len(digests) == len(rows)


def test_prune_drops_events_past_retention(audit_target):
    database = Database(audit_target)
    database.initialize()
    settings = settings_with(audit_log_enabled=True, audit_retention_days=30)
    database.record_audit_event(_expired_event())
    audit_event(
        database,
        settings,
        principal_kind="user",
        principal_id="u1",
        action="models:read",
        outcome="allow",
    )
    with database.connect() as connection:
        remaining = connection.execute("SELECT outcome FROM audit_events").fetchall()
    assert len(remaining) == 1


def test_key_scopes_become_atoms():
    principal = principal_for_key({"id": "k1", "scopes": ["search", "queue"], "name": "ci"}, None)
    assert principal.kind == "agent"
    assert principal.atoms == frozenset({"models:read", "models:download"})
    user = principal_for_user({"id": "u1", "role": "viewer", "username": "reader"})
    assert user.atoms == frozenset({"models:read"})
    admin = principal_for_user({"id": "u2", "role": "admin", "username": "keeper"})
    assert "users:admin" in admin.atoms
