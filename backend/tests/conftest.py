"""Keep the app's import-time service bindings in the test environment.

Route tests use SQLite by default. PostgreSQL cases require an explicit
TEST_POSTGRES_URL and get their own schema, including in subprocesses.
"""

import dataclasses
import os
import tempfile
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

_CACHE_ROOT = Path(tempfile.gettempdir()) / "mh-test-space"
os.environ.pop("DATABASE_URL", None)
os.environ.setdefault("DATA_DIR", str(_CACHE_ROOT / "data"))
os.environ.setdefault("MODEL_STORAGE", str(_CACHE_ROOT / "models"))

# Route-level test infra, promoted from test_agentkeys.py so every
# through-the-app test shares one fixture (D8 coverage pass).
import pytest

import app.config as config
import app.main as main_module
import app.mcp_server as mcp_module
from app.library_files import LIBRARY_DB_FILENAME


@pytest.fixture
def postgres_url():
    """One schema per test, shared by every connection and verifier process."""
    url = os.getenv("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_URL is not configured")

    import psycopg
    from psycopg import sql

    parts = urlsplit(url)
    if parts.scheme not in {"postgres", "postgresql"}:
        pytest.fail("TEST_POSTGRES_URL must be a PostgreSQL URL")
    schema = f"test_{uuid.uuid4().hex}"
    name = sql.Identifier(schema)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    # A single-schema search path prevents fallback to tables in public.
    options = query.get("options", "")
    query["options"] = f"{options} -csearch_path={schema} -clock_timeout=10s".strip()
    scoped = parts._replace(query=urlencode(query, safe="", quote_via=quote)).geturl()
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(name))
        try:
            with psycopg.connect(scoped) as probe:
                assert probe.execute("SELECT current_schemas(false)::text[]").fetchone()[0] == [schema]
            yield scoped
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(name))


@pytest.fixture(params=["sqlite", "postgresql"])
def audit_target(request, tmp_path):
    if request.param == "postgresql":
        return request.getfixturevalue("postgres_url")
    return tmp_path / LIBRARY_DB_FILENAME


@pytest.fixture()
def client(monkeypatch, request):
    """A booted app with a fresh database. conftest has already pointed
    the import-time service bindings at throwaway directories; this
    fixture starts every test's app on a blank database and relaxes the
    cookie flags so the plain-HTTP test client can hold the session."""
    database = main_module.database
    url = None
    if getattr(request, "param", "sqlite") == "postgresql":
        url = request.getfixturevalue("postgres_url")
        # Auth, Hub and background services all hold the same Database instance.
        # Keep those references intact and restore the original target after shutdown.
        monkeypatch.setattr(database, "backend", "postgresql")
        monkeypatch.setattr(database, "path", None)
        monkeypatch.setattr(database, "_database_url", url)
    elif database.path is not None:
        database.path.unlink(missing_ok=True)

    # The auth service is a module singleton; its in-memory rate limiter
    # outlives any fixture-fresh database, so this fixture clears it
    # exactly like the disk state.
    with main_module.auth._attempt_lock:
        main_module.auth._attempts.clear()

    isolated = dataclasses.replace(config.settings, database_url=url, allow_insecure_cookies=True)
    monkeypatch.setattr(config, "settings", isolated)
    monkeypatch.setattr(main_module, "settings", isolated)
    monkeypatch.setattr(mcp_module, "app_settings", isolated)
    # The auth service captured the real settings at import; cookies get
    # their flags from it at request time.
    monkeypatch.setattr(main_module.auth, "settings", isolated)

    from fastapi.testclient import TestClient

    with TestClient(main_module.app) as test_client:
        yield test_client


@pytest.fixture()
def sign_in(client):
    """Create the owner account on the fresh app; the session cookie
    stays in the test client, and the CSRF token comes back for writes."""
    response = client.post(
        "/api/auth/setup",
        json={"username": "keeper", "display_name": "Keeper", "password": "longenough1"},
    )
    assert response.status_code == 201, response.text
    return response.json()["csrf_token"]
