"""The append-only, hash-chained audit log.

When enabled, the optional JSON stream mirrors committed decisions.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

from .rbac import principal_for_user


AUDIT_FIELDS = (
    "occurred_at",
    "principal_kind",
    "principal_id",
    "action",
    "resource",
    "outcome",
    "reason",
    "client_ip",
    "request_id",
)
GENESIS_PREV_HASH = "0" * 64


def audit_payload(record: dict) -> str:
    return "|".join(str(record.get(key, "")) for key in AUDIT_FIELDS)


def audit_hash(prev_hash: str, record: dict) -> str:
    import hashlib

    return hashlib.sha256(f"{prev_hash}|{audit_payload(record)}".encode("utf-8")).hexdigest()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def audit_event(
    database: Any,
    settings: Any,
    *,
    principal_kind: str,
    principal_id: str | None,
    action: str,
    outcome: str,
    reason: str | None = None,
    resource: str | None = None,
    client_ip: str | None = None,
    request_id: str | None = None,
) -> None:
    if not getattr(settings, "audit_log_enabled", False):
        return
    retention_days = int(getattr(settings, "audit_retention_days", 90) or 0)
    cutoff = None
    if retention_days > 0:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
    committed = database.record_audit_event(
        {
            "occurred_at": _now_iso(),
            "principal_kind": principal_kind,
            "principal_id": principal_id,
            "action": action,
            "resource": resource,
            "outcome": outcome,
            "reason": reason,
            "client_ip": client_ip,
            "request_id": request_id,
        },
        cutoff=cutoff,
    )
    if getattr(settings, "audit_log_stdout", False):
        # Write a whole line at once, including the delimiter, so concurrent
        # requests cannot insert another JSON object before the newline.
        sys.stdout.write(json.dumps({"event": "audit", **committed}) + "\n")
        sys.stdout.flush()


def audit_user_action(database: Any, settings: Any, request: Any, user: dict, action: str, outcome: str, reason: str | None = None) -> None:
    principal = principal_for_user(user)
    audit_event(
        database,
        settings,
        principal_kind=principal.kind,
        principal_id=principal.id,
        action=action,
        outcome=outcome,
        reason=reason,
        client_ip=getattr(request.state, "client_ip", None),
        request_id=getattr(request.state, "request_id", None),
    )
