"""The one decision function. Everything else talks to this."""

from __future__ import annotations

from typing import Any

from .agentkeys import AgentOwner
from .rbac import Principal


def authorize(
    principal: Principal,
    atom: str,
    *,
    database: Any,
    settings: Any,
    action: str | None = None,
    resource: str | None = None,
    client_ip: str | None = None,
    request_id: str | None = None,
    acting_user: dict | None = None,
) -> bool:
    allow = atom in principal.atoms
    if getattr(settings, "audit_log_enabled", False):
        from .audit import audit_event

        # A repository grant is evaluated for the owner after the key
        # passed its own gate. Keep the key as the actor at both checks.
        delegate = acting_user if isinstance(acting_user, AgentOwner) else None
        audit_event(
            database,
            settings,
            principal_kind="agent" if delegate else principal.kind,
            principal_id=delegate.key_id if delegate else principal.id,
            action=action or atom,
            outcome="allow" if allow else "deny",
            resource=resource,
            client_ip=delegate.client_ip if delegate else client_ip,
            request_id=delegate.request_id if delegate else request_id,
        )
    return allow
