#!/usr/bin/env python3
"""Generate docs/rbac-matrix.md — route x role, straight from the app.

Run from the repo root:  PYTHONPATH=backend python scripts/rbac_matrix.py
CI (and pytest) fails when the committed file drifts from the code.
"""

from __future__ import annotations

import inspect
import sys

from fastapi.routing import APIRoute

import app.main as main_module
from app.mcp_server import tool_definitions
from app.rbac import ROLE_ATOMS

def gate_of(route: APIRoute):
    if not route.dependant.dependencies:
        return ("public", None)
    for dependant in route.dependant.dependencies:
        call = inspect.unwrap(dependant.call)
        atom = getattr(call, "atom", None)
        if atom:
            return ("atom", atom)
        if getattr(call, "self_service", False):
            return ("self", None)
        if call.__module__ == "app.main" and call.__name__ == "require_user":
            return ("identity", None)
        # MCP: any principal, per-tool scopes at dispatch.
        if call.__module__ == "app.main" and call.__name__ == "dependency":
            return ("mcp", None)
    return None


def cell(gate, role) -> str:
    kind, atom = gate
    if kind == "atom":
        return "✓" if atom in ROLE_ATOMS[role] else "✗"
    if kind == "self":
        return "✓"
    if kind == "identity":
        return "✓"
    if kind == "mcp":
        return "✓"
    if kind == "public":
        return "✓"
    raise AssertionError(kind)


def walk_api_routes(routes):
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
            continue
        inner = getattr(route, "original_router", None)
        inner_routes = getattr(inner, "routes", None) if inner is not None else None
        if inner_routes:
            yield from walk_api_routes(inner_routes)


def main() -> int:
    rows = []
    for route in walk_api_routes(main_module.app.routes):
        methods = sorted(method for method in route.methods if method not in {"HEAD", "OPTIONS"})
        if not methods:
            continue
        gate = gate_of(route)
        if gate is None:
            print(f"unclassifiable route: {sorted(route.methods)} {route.path}", file=sys.stderr)
            for dep in route.dependant.dependencies:
                print(f"  dep: {dep.call}", file=sys.stderr)
            return 1
        rows.append((route.path, ",".join(methods), gate))
    rows.sort(key=lambda row: (row[0], row[1]))

    print("# RBAC matrix\n")
    print("Generated from registered routes and tools. Role columns show defaults. "
          "Groups add permissions, and repository grants apply to individual uploads. "
          "Agent keys use their own scopes. Only `public` routes answer anonymous callers.")
    print("\n| Method | Path | Gate | Viewer | Member | Admin |")
    print("| --- | --- | --- | --- | --- | --- |")
    for path, method, gate in rows:
        kind, atom = gate
        if kind == "atom":
            label = f"`{atom}`"
        elif kind == "self":
            label = "self-service (no atom)"
        elif kind == "identity":
            label = "any signed-in"
        elif kind == "mcp":
            label = "MCP / see tools below"
        elif kind == "public":
            label = "public (unauthenticated)"
        else:
            raise AssertionError(kind)
        print(f"| {method} | `{path}` | {label} | {cell(gate, 'viewer')} | {cell(gate, 'member')} | {cell(gate, 'admin')} |")
    print("\n## MCP tools\n")
    print("Session permissions include group membership. Each key needs the listed scope. "
          "Repository visibility still applies.\n")
    print("| Tool | Session permission | Key scope |")
    print("| --- | --- | --- |")
    for tool in tool_definitions():
        print(f"| `{tool['name']}` | `{tool['requiredPermission']}` | `{tool['requiredScope']}` |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
