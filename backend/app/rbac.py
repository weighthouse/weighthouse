"""Role and permission atoms.

Atoms are the smallest unit of authorization; roles are named bundles of
atoms. Enforcement lives in exactly one decision function; this module is
the vocabulary and the shipped bundles, nothing more.
"""

from __future__ import annotations

from dataclasses import dataclass, field

ATOMS = (
    "models:read",
    "models:download",
    "library:move",
    "library:delete",
    "library:scan",
    "notes:write",
    "hub:read",
    "hub:pull",
    "repo:read",
    "repo:download",
    "repo:admin",
    "repo:delete",
    "users:admin",
    "settings:admin",
    "keys:admin",
    "audit:read",
    "uploads:create",
    "uploads:manage",
)
ATOM_SET = frozenset(ATOMS)

ROLES = ("viewer", "member", "admin")
_REPO_PREFIX = "repo:"

_REPO_ATOMS = frozenset({"repo:read", "repo:download", "repo:admin", "repo:delete"})
_MEMBER_EXCLUSIONS = frozenset(
    {
        "users:admin",
        "settings:admin",
        "keys:admin",
        "audit:read",
    }
    | _REPO_ATOMS
)
_VIEWER_ATOMS = frozenset({"models:read"})

ROLE_ATOMS = {
    "viewer": _VIEWER_ATOMS,
    "member": ATOM_SET - _MEMBER_EXCLUSIONS,
    "admin": ATOM_SET,
}


def is_valid_role(role: object) -> bool:
    return isinstance(role, str) and role in ROLE_ATOMS


def atoms_for_role(role: str) -> frozenset[str]:
    atoms = ROLE_ATOMS.get(role)
    if atoms is None:
        raise ValueError(f"Unknown role {role!r}.")
    return atoms


def role_has_atom(role: str, atom: str) -> bool:
    return atom in atoms_for_role(role)


SCOPE_TO_ATOM = {
    "search": frozenset({"models:read"}),
    "read": frozenset({"models:read"}),
    "queue": frozenset({"models:download"}),
    "mutate": frozenset({"library:move", "library:delete", "library:scan", "notes:write"}),
    "hub:read": frozenset({"hub:read"}),
    "hub:pull": frozenset({"hub:pull"}),
}


@dataclass(frozen=True)
class Principal:
    kind: str
    id: str | None
    role: str | None
    atoms: frozenset[str] = field(compare=False)
    name: str | None = None


def principal_for_user(user: dict, extra_atoms: frozenset[str] = frozenset()) -> Principal:
    role = user.get("role") or "member"
    base = atoms_for_role(role) if is_valid_role(role) else frozenset()
    return Principal(
        kind="user",
        id=user.get("id"),
        role=role,
        atoms=base | extra_atoms,
        name=user.get("username") or user.get("display_name"),
    )


def principal_for_key(key: dict, user: dict | None) -> Principal:
    scopes = key.get("scopes") or []
    atoms: frozenset[str] = frozenset()
    for scope in scopes:
        atoms |= SCOPE_TO_ATOM.get(scope, frozenset())
    return Principal(
        kind="agent",
        id=key.get("id"),
        role=None,
        atoms=atoms,
        name=key.get("name"),
    )


def is_repo_atom(atom: str) -> bool:
    """repo:* atoms are per-repository grants, never org-wide permissions."""
    return isinstance(atom, str) and atom.startswith(_REPO_PREFIX)
