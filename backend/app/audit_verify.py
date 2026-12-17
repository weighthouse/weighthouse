"""Verify retained events against genesis or the last retention checkpoint.

Run with ``python -m app.audit_verify``. Reads the checkpoint and log in
one snapshot. Exits 0 on success, 1 on a broken chain, 2 on a read error.
"""

from __future__ import annotations

import sys

from .audit import AUDIT_FIELDS, GENESIS_PREV_HASH, audit_hash
from .config import Settings
from .database import Database


def _log(message: str) -> None:
    print(message, flush=True)


def main() -> int:
    settings = Settings()
    database = Database(settings.database_target)
    try:
        with database.connect() as connection:
            if database.backend == "postgresql":
                connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                exists = connection.execute("SELECT to_regclass('audit_checkpoint') AS name").fetchone()["name"]
            else:
                connection.execute("BEGIN")
                exists = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'audit_checkpoint'"
                ).fetchone()
            # An older database without the table still starts at genesis.
            anchor = connection.execute(
                "SELECT seq, hash FROM audit_checkpoint WHERE id = 1"
            ).fetchone() if exists else None
            rows = connection.execute(
                """
                SELECT seq, occurred_at, principal_kind, principal_id, action,
                       resource, outcome, reason, client_ip, request_id,
                       prev_hash, hash
                FROM audit_events
                ORDER BY seq ASC
                """
            ).fetchall()
    except Exception as error:
        _log(f"FAIL  unable to read audit_events: {error}")
        return 2

    if anchor:
        if anchor["seq"] <= 0 or len(anchor["hash"]) != 64 or anchor["hash"] == GENESIS_PREV_HASH:
            _log("FAIL  invalid retention checkpoint")
            return 1
        _log(f"Retention checkpoint through seq {anchor['seq']}")
        if rows and rows[0]["seq"] <= anchor["seq"]:
            _log("FAIL  checkpoint overlaps retained events")
            return 1
    if not rows:
        _log("OK  audit_events is empty; nothing to verify")
        return 0

    previous = anchor["hash"] if anchor else GENESIS_PREV_HASH
    for row in rows:
        record = {key: row[key] for key in AUDIT_FIELDS}
        expected = audit_hash(previous, record)
        if row["prev_hash"] != previous:
            _log(f"FAIL  seq {row['seq']}: prev_hash does not match the chain")
            return 1
        if row["hash"] != expected:
            _log(f"FAIL  seq {row['seq']} ({row['occurred_at']}): hash does not match its payload")
            return 1
        previous = row["hash"]

    _log(
        f"OK  {len(rows)} event(s) verified; "
        f"chain {rows[0]['occurred_at']} → {rows[-1]['occurred_at']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
