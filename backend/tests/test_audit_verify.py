"""The chain verifier: intact chain, tampered row, empty log."""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from app.audit import audit_event
from app.config import Settings
from app.database import Database

REPO_ROOT = Path(__file__).resolve().parents[2]


def _run_verify(target: Path | str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if isinstance(target, Path):
        env.pop("DATABASE_URL", None)
        env["DATA_DIR"] = str(target.parent)
    else:
        env["DATABASE_URL"] = target
    env["PYTHONPATH"] = str(REPO_ROOT / "backend")
    return subprocess.run(
        [sys.executable, "-m", "app.audit_verify"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_chain_verifies_intact(audit_target):
    database = Database(audit_target)
    database.initialize()
    settings = dataclasses.replace(Settings(), audit_log_enabled=True)
    for index in range(3):
        audit_event(
            database,
            settings,
            principal_kind="user",
            principal_id="u1",
            action="models:read",
            outcome="allow",
            resource=f"acme/repo-{index}",
        )
    result = _run_verify(audit_target)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "3 event(s) verified" in result.stdout


def test_tampered_row_breaks_the_chain(audit_target):
    database = Database(audit_target)
    database.initialize()
    settings = dataclasses.replace(Settings(), audit_log_enabled=True)
    for index in range(3):
        audit_event(
            database,
            settings,
            principal_kind="user",
            principal_id="u1",
            action="models:read",
            outcome="allow",
        )
    with database.connect() as connection:
        connection.execute("UPDATE audit_events SET reason = 'forged' WHERE seq = 1")
    result = _run_verify(audit_target)
    assert result.returncode == 1
    assert "FAIL" in result.stdout


def test_empty_log_verifies(audit_target):
    database = Database(audit_target)
    database.initialize()
    result = _run_verify(audit_target)
    assert result.returncode == 0
    assert "empty" in result.stdout


@pytest.mark.parametrize("client", ["sqlite", "postgresql"], indirect=True)
def test_audit_reader_requires_admin(client, sign_in):
    assert client.get("/api/admin/audit-events").status_code == 200

    create = client.post(
        "/api/users",
        json={"username": "reader", "display_name": "Reader", "password": "longenough1", "role": "viewer"},
        headers={"X-CSRF-Token": sign_in},
    )
    assert create.status_code == 201
    from fastapi.testclient import TestClient
    import app.main as main_module

    reader = TestClient(main_module.app)
    reader.post("/api/auth/login", json={"username": "reader", "password": "longenough1"})
    assert reader.get("/api/admin/audit-events").status_code == 403


def _append(database, day):
    database.record_audit_event({
        "occurred_at": f"2026-01-{day:02d}T00:00:00+00:00",
        "principal_kind": "agent", "principal_id": "k1", "action": "hub:read",
        "resource": None, "outcome": "allow", "reason": None,
        "client_ip": None, "request_id": None,
    })


def test_retention_checkpoint_survives_restart_multiple_prunes_and_empty_log(audit_target):
    db = Database(audit_target)
    db.initialize()
    for day in (1, 2, 3, 4):
        _append(db, day)
    assert db.prune_audit_events("2026-01-02") == 1
    db = Database(audit_target)
    db.initialize()
    assert db.prune_audit_events("2026-01-04") == 2
    result = _run_verify(audit_target)
    assert result.returncode == 0 and "checkpoint through seq 3" in result.stdout
    assert db.prune_audit_events("2026-01-06") == 1
    _append(db, 6)
    with db.connect() as connection:
        checkpoint = connection.execute("SELECT * FROM audit_checkpoint").fetchone()
        event = connection.execute("SELECT * FROM audit_events").fetchone()
    assert checkpoint["seq"] == 4 and event["prev_hash"] == checkpoint["hash"]
    assert _run_verify(audit_target).returncode == 0


def test_verification_rejects_missing_first_retained_event_and_preserves_evidence(audit_target):
    db = Database(audit_target)
    db.initialize()
    for day in (1, 2, 3):
        _append(db, day)
    assert db.prune_audit_events("2026-01-02") == 1
    with db.connect() as connection:
        connection.execute("DELETE FROM audit_events WHERE seq = 2")
    assert db.prune_audit_events("2026-01-04") == 0
    result = _run_verify(audit_target)
    assert result.returncode == 1 and "seq 3" in result.stdout


def test_retention_stops_at_first_unexpired_row_and_rejects_corrupt_prefix(audit_target):
    db = Database(audit_target)
    db.initialize()
    for day in (1, 4, 2, 3):
        _append(db, day)
    assert db.prune_audit_events("2026-01-03") == 1
    assert _run_verify(audit_target).returncode == 0
    with db.connect() as connection:
        connection.execute("UPDATE audit_events SET reason = 'edited' WHERE seq = 2")
    assert db.prune_audit_events("2026-01-05") == 0
    assert _run_verify(audit_target).returncode == 1


def test_legacy_database_does_not_trust_arbitrary_first_link(audit_target):
    db = Database(audit_target)
    db.initialize()
    _append(db, 1)
    _append(db, 2)
    with db.connect() as connection:
        connection.execute("DROP TABLE audit_checkpoint")
    assert _run_verify(audit_target).returncode == 0
    with db.connect() as connection:
        connection.execute("DELETE FROM audit_events WHERE seq = 1")
    assert _run_verify(audit_target).returncode == 1


def test_postgres_concurrent_writers_share_one_chain(postgres_url, capsys):
    database = Database(postgres_url)
    database.initialize()
    settings = dataclasses.replace(Settings(), audit_log_enabled=True, audit_log_stdout=True)
    writers, rounds = 4, 3
    ready = Barrier(writers, timeout=10)

    def write(worker):
        # Independent Database objects force PostgreSQL to serialize appends.
        # Sharing one would only exercise the Python lock.
        writer = Database(postgres_url)
        for index in range(rounds):
            ready.wait()
            audit_event(
                writer, settings, principal_kind="agent", principal_id=f"key-{worker}",
                action="hub:read", outcome="allow", request_id=f"{worker}-{index}",
            )

    with ThreadPoolExecutor(max_workers=writers) as pool:
        list(pool.map(write, range(writers)))

    with database.connect() as connection:
        rows = connection.execute("SELECT * FROM audit_events ORDER BY seq").fetchall()
    assert len(rows) == writers * rounds
    assert {row["request_id"] for row in rows} == {
        f"{worker}-{index}" for worker in range(writers) for index in range(rounds)
    }
    # A writer can be descheduled between committing and emitting its line.
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert sorted(events, key=lambda event: event["seq"]) == [
        {"event": "audit", **row} for row in rows
    ]
    result = _run_verify(postgres_url)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"{len(rows)} event(s) verified" in result.stdout


def test_postgres_verifier_reads_one_snapshot_during_retention(postgres_url, monkeypatch, capsys):
    from app import audit_verify

    writer = Database(postgres_url)
    writer.initialize()
    for day in (1, 2, 3):
        _append(writer, day)
    assert writer.prune_audit_events("2026-01-02") == 1

    # Commit a second prune between the verifier's two reads, without sleeps.
    reader = Database(postgres_url)
    connection = reader.connect()
    execute = connection.execute

    def execute_with_prune(query, parameters=()):
        cursor = execute(query, parameters)
        if "FROM audit_checkpoint" in query:
            assert writer.prune_audit_events("2026-01-03") == 1
        return cursor

    monkeypatch.setattr(connection, "execute", execute_with_prune)
    monkeypatch.setattr(reader, "connect", lambda: connection)
    monkeypatch.setattr(audit_verify, "Database", lambda target: reader)
    assert audit_verify.main() == 0
    output = capsys.readouterr().out
    assert "checkpoint through seq 1" in output
    assert "2 event(s) verified" in output

    result = _run_verify(postgres_url)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "checkpoint through seq 2" in result.stdout
    assert "1 event(s) verified" in result.stdout
