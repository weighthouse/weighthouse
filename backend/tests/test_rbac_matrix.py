"""The committed matrix must match the app, or someone changed a door
without moving the doc. Regenerate with:
    PYTHONPATH=backend python scripts/rbac_matrix.py > docs/rbac-matrix.md
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_committed_matrix_matches_the_app():
    expected = (REPO_ROOT / "docs" / "rbac-matrix.md").read_text()
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "rbac_matrix.py")],
        cwd=REPO_ROOT,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(REPO_ROOT / "backend")},
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout == expected, (
        "docs/rbac-matrix.md is stale — regenerate it and commit the result"
    )
