"""Role presets: atoms, ordering, and the users-table migration gate."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.rbac import ATOMS, ROLE_ATOMS, ROLES, atoms_for_role, is_valid_role, role_has_atom


def test_atom_set_is_the_union_of_every_role():
    union = frozenset().union(*ROLE_ATOMS.values())
    assert union == frozenset(ATOMS)


def test_roles_are_nested():
    viewer, member, admin = (ROLE_ATOMS[role] for role in ROLES)
    assert viewer < member < admin


def test_member_excludes_exactly_the_admin_atoms():
    assert ROLE_ATOMS["member"] == frozenset(ATOMS) - {
        "users:admin",
        "settings:admin",
        "keys:admin",
        "audit:read",
        "repo:read",
        "repo:download",
        "repo:admin",
        "repo:delete",
    }


def test_no_role_holds_repo_atoms_by_name():
    for role in ("viewer", "member"):
        assert not any(atom.startswith("repo:") for atom in ROLE_ATOMS[role])
    assert all(atom.startswith("repo:") for atom in ROLE_ATOMS["admin"] if atom.startswith("repo:"))


def test_admin_is_everything():
    assert ROLE_ATOMS["admin"] == frozenset(ATOMS)


def test_viewer_is_read_only():
    assert ROLE_ATOMS["viewer"] == frozenset({"models:read"})


def test_role_validation():
    assert is_valid_role("viewer")
    assert is_valid_role("member")
    assert is_valid_role("admin")
    assert not is_valid_role("operator")
    assert not is_valid_role("")
    assert not is_valid_role(3)
    assert atoms_for_role("viewer") == ROLE_ATOMS["viewer"]
    assert role_has_atom("viewer", "models:read")
    assert not role_has_atom("viewer", "models:download")
    with pytest.raises(ValueError):
        atoms_for_role("bogus")


def test_legacy_users_table_gains_the_viewer_role(tmp_path: Path):
    path = tmp_path / "library.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE users (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE sessions (
            token_hash TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            csrf_token TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        INSERT INTO users VALUES
            ('u1', 'keeper', 'Keeper', 'x', 'admin', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'),
            ('u2', 'member', 'Member', 'x', 'member', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
        INSERT INTO sessions VALUES ('s1', 'u1', 'csrf', '2026-01-01T00:00:00+00:00', '2999-01-01T00:00:00+00:00');
        """
    )
    connection.close()

    from app.database import Database

    database = Database(path)
    database.initialize()
    with database.connect() as connection:
        roles = [row["role"] for row in connection.execute("SELECT role FROM users ORDER BY id").fetchall()]
        connection.execute(
            "INSERT INTO users VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("u3", "reader", "Reader", "x", "viewer", "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
        )
        session = connection.execute("SELECT user_id FROM sessions WHERE token_hash = 's1'").fetchone()
    assert roles == ["admin", "member"]
    assert session["user_id"] == "u1"
