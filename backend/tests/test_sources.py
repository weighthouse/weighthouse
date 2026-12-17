"""The source registry and the pre-source schema migration.

The migration tests synthesize a 2.0.1-era database by hand: the fixture
DDL below is the schema as of 2.0.1, frozen — do not "modernize" it.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app import config as config_module
from app.database import Database
from app.sources import (
    SourceConfigError,
    build_sources,
    validate_source_id,
)


def _settings(**overrides):
    base = dict(
        model_storage=Path("/tmp/x/models"),
        data_dir=Path("/tmp/x/data"),
        model_storage_backend="filesystem",
        database_url=None,
        hf_endpoint="https://huggingface.co",
        hf_token=None,
        modelscope_endpoint=None,
        enable_modelscope=False,
        disable_huggingface=False,
        sources_json=None,
    )
    base.update(overrides)
    return config_module.Settings(**base)


def _clear_env(monkeypatch: pytest.MonkeyPatch):
    for name in (
        "HF_TOKEN",
        "HF_ENDPOINT",
        "MODELSCOPE_API_TOKEN",
        "MODELSCOPE_TOKEN",
        "MODELSCOPE_ENDPOINT",
        "ENABLE_MODELSCOPE",
        "DISABLE_HUGGINGFACE",
        "SOURCES_JSON",
    ):
        monkeypatch.delenv(name, raising=False)


def test_default_build_enables_huggingface_only(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    registry = build_sources(_settings())
    assert registry.primary_id == "huggingface"
    enabled = {profile.id for profile in registry.enabled_sources()}
    assert enabled == {"huggingface"}
    ms = next(p for p in registry.enabled_sources()).capabilities
    assert ms.default_revision == "main"


def test_modelscope_opt_in(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    registry = build_sources(_settings(enable_modelscope=True))
    enabled = {profile.id for profile in registry.enabled_sources()}
    assert enabled == {"huggingface", "modelscope"}
    ms = next(p for p in registry.enabled_sources() if p.id == "modelscope")
    assert ms.capabilities.default_revision == "master"
    assert ms.token_env == "MODELSCOPE_API_TOKEN"


def test_modelscope_token_alias(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("MODELSCOPE_TOKEN", "ms-alias-token")
    registry = build_sources(_settings(enable_modelscope=True))
    ms = next(p for p in registry.enabled_sources() if p.id == "modelscope")
    assert ms.token == "ms-alias-token"
    assert ms.token_configured


def test_modelscope_native_token_wins_over_alias(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("MODELSCOPE_API_TOKEN", "ms-native")
    monkeypatch.setenv("MODELSCOPE_TOKEN", "ms-alias")
    registry = build_sources(_settings(enable_modelscope=True))
    ms = next(p for p in registry.enabled_sources() if p.id == "modelscope")
    assert ms.token == "ms-native"


def test_modelscope_only_deployment(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    registry = build_sources(
        _settings(enable_modelscope=True, disable_huggingface=True)
    )
    assert registry.primary_id == "modelscope"
    assert {profile.id for profile in registry.enabled_sources()} == {"modelscope"}


def test_all_sources_disabled_is_a_closed_library(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    registry = build_sources(_settings(disable_huggingface=True))
    assert registry.enabled_sources() == []
    assert registry.primary_id is None

    # Fetches are refused with one honest error; stored copies are served.
    with pytest.raises(SourceConfigError) as error:
        registry.primary
    assert "stored copies only" in str(error.value)

    with pytest.raises(SourceConfigError):
        registry.resolve(None)
    with pytest.raises(SourceConfigError):
        registry.get("huggingface")

    payload = registry.health_payload()
    assert all(entry["enabled"] is False for entry in payload)


def test_closed_library_downloads_refuse_honestly(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    registry = build_sources(_settings(disable_huggingface=True))

    from app import downloads as downloads_module
    from app import main as main_module  # noqa: F401 - ensure import side is fine

    manager = downloads_module.DownloadManager(
        _settings(disable_huggingface=True),
        main_module.database,
        None,
        None,
        None,
        sources=registry,
    )
    with pytest.raises(SourceConfigError):
        manager._resolve_source(None)


def test_sources_json_custom_profile(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    payload = json.dumps([
        {"id": "mirror", "provider": "huggingface",
         "endpoint": "https://hf-mirror.example.com",
         "token_env": "MIRROR_TOKEN", "enabled": True, "primary": True},
    ])
    registry = build_sources(_settings(sources_json=payload))
    profile = registry.get("mirror")
    assert profile.enabled
    assert profile.primary
    assert profile.endpoint == "https://hf-mirror.example.com"


def test_sources_json_inline_token_is_refused(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    payload = json.dumps([
        {"id": "bad", "provider": "huggingface", "token": "hf-secret-inline"},
    ])
    with pytest.raises(SourceConfigError) as error:
        build_sources(_settings(sources_json=payload))
    assert "token_env" in str(error.value)
    assert "hf-secret-inline" not in str(error.value)


def test_sources_json_rejects_credentials_in_endpoint(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    payload = json.dumps([
        {"id": "bad", "provider": "huggingface",
         "endpoint": "https://user:pass@example.com"},
    ])
    with pytest.raises(SourceConfigError) as error:
        build_sources(_settings(sources_json=payload))
    assert "credentials" in str(error.value)


def test_sources_json_rejects_endpoint_with_path(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    payload = json.dumps([
        {"id": "bad", "provider": "huggingface",
         "endpoint": "https://hf.example.com/api"},
    ])
    with pytest.raises(SourceConfigError):
        build_sources(_settings(sources_json=payload))


def test_sources_json_rejects_duplicate_ids(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    payload = json.dumps([
        {"id": "dupe", "provider": "huggingface"},
        {"id": "dupe", "provider": "modelscope"},
    ])
    with pytest.raises(SourceConfigError):
        build_sources(_settings(sources_json=payload))


def test_sources_json_rejects_unknown_provider(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    payload = json.dumps([{"id": "x", "provider": "acme-hub"}])
    with pytest.raises(SourceConfigError):
        build_sources(_settings(sources_json=payload))


def test_sources_json_multiple_primaries_refused(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    payload = json.dumps([
        {"id": "a", "provider": "huggingface", "primary": True},
        {"id": "b", "provider": "modelscope", "primary": True},
    ])
    with pytest.raises(SourceConfigError):
        build_sources(_settings(sources_json=payload))


def test_sources_json_invalid(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    with pytest.raises(SourceConfigError):
        build_sources(_settings(sources_json="{not json"))


def test_disabled_source_is_not_resolvable(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    registry = build_sources(_settings())
    with pytest.raises(SourceConfigError):
        registry.get("modelscope")
    assert registry.resolve(None).id == "huggingface"
    with pytest.raises(SourceConfigError):
        registry.resolve("not-a-source")


def test_health_payload_omits_secret_values(monkeypatch: pytest.MonkeyPatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("HF_TOKEN", "hf-super-secret-value")
    registry = build_sources(_settings(hf_token="hf-super-secret-value"))
    payload = json.dumps(registry.health_payload())
    assert "hf-super-secret-value" not in payload
    assert '"token_configured": true' in payload


@pytest.mark.parametrize("value,ok", [
    ("huggingface", True),
    ("modelscope", True),
    ("a", True),
    ("x" * 32, True),
    ("x" * 33, False),
    ("HF", False),
    ("with space", False),
    ("..", False),
    ("a/b", False),
    ("-leading", False),
    ("", False),
])
def test_validate_source_id(value: str, ok: bool):
    if ok:
        assert validate_source_id(value) == value
    else:
        with pytest.raises(ValueError):
            validate_source_id(value)


_LEGACY_DDL = """
CREATE TABLE users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE agent_keys (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    key_hint TEXT NOT NULL DEFAULT '',
    scopes_json TEXT NOT NULL DEFAULT '[]',
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    last_used_at TEXT,
    revoked_at TEXT
);
CREATE TABLE agent_key_events (
    id TEXT PRIMARY KEY,
    key_id TEXT NOT NULL REFERENCES agent_keys(id) ON DELETE CASCADE,
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    status INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE watched_models (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    repo_id TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    last_seen_sha TEXT,
    upstream_sha TEXT,
    changed_at TEXT,
    checked_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, repo_id)
);
CREATE TABLE model_notes (
    id TEXT PRIMARY KEY,
    repo_id TEXT NOT NULL,
    author_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    shared INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE downloads (
    id TEXT PRIMARY KEY,
    repo_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    status TEXT NOT NULL,
    total_bytes INTEGER NOT NULL DEFAULT 0,
    downloaded_bytes INTEGER NOT NULL DEFAULT 0,
    progress REAL NOT NULL DEFAULT 0,
    speed_bps REAL NOT NULL DEFAULT 0,
    error TEXT,
    target_path TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT,
    user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    queued_at TEXT
);
CREATE TABLE local_models (
    repo_id TEXT PRIMARY KEY,
    relative_path TEXT NOT NULL UNIQUE,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    file_count INTEGER NOT NULL DEFAULT 0,
    modified_at TEXT NOT NULL,
    downloaded_at TEXT,
    revision TEXT,
    sha TEXT,
    pipeline_tag TEXT,
    library_name TEXT,
    license TEXT,
    tags_json TEXT NOT NULL DEFAULT '[]',
    config_json TEXT NOT NULL DEFAULT '{}',
    source_url TEXT,
    managed INTEGER NOT NULL DEFAULT 0,
    storage_backend TEXT NOT NULL DEFAULT 'filesystem',
    cached INTEGER NOT NULL DEFAULT 1,
    remote_uri TEXT,
    location TEXT NOT NULL DEFAULT 'primary',
    parameter_count INTEGER
);
CREATE TABLE runtime_jobs (
    id TEXT PRIMARY KEY,
    target_id TEXT NOT NULL,
    target_name TEXT NOT NULL,
    target_kind TEXT NOT NULL CHECK (target_kind IN ('ollama', 'vllm')),
    repo_id TEXT NOT NULL,
    runtime_model_name TEXT NOT NULL,
    source_file TEXT,
    status TEXT NOT NULL,
    total_bytes INTEGER NOT NULL DEFAULT 0,
    processed_bytes INTEGER NOT NULL DEFAULT 0,
    progress REAL NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT,
    user_id TEXT REFERENCES users(id) ON DELETE SET NULL
);
CREATE UNIQUE INDEX idx_runtime_jobs_active_model
    ON runtime_jobs(target_id, repo_id)
    WHERE status IN ('queued', 'preparing', 'transferring', 'loading');
CREATE TABLE collections (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, name)
);
CREATE TABLE saved_models (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    repo_id TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, repo_id)
);
CREATE TABLE collection_items (
    collection_id TEXT NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    saved_model_id TEXT NOT NULL REFERENCES saved_models(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY(collection_id, saved_model_id)
);
CREATE TABLE owned_repositories (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    repo_id TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    visibility TEXT NOT NULL DEFAULT 'private'
        CHECK (visibility IN ('private', 'shared')),
    status TEXT NOT NULL DEFAULT 'uploading'
        CHECK (status IN ('uploading', 'ready')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE model_card_snapshots (
    repo_id TEXT NOT NULL,
    sha TEXT NOT NULL,
    card_text TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (repo_id, sha)
);
"""


def _legacy_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.executescript(_LEGACY_DDL)
        connection.execute(
            "INSERT INTO users VALUES ('u-1', 'keeper', 'Keeper', 'hash', "
            "'admin', '2026-01-01', '2026-01-01')"
        )
        connection.execute(
            "INSERT INTO local_models VALUES ('acme/rocket', 'acme/rocket', 100, 2, "
            "'2026-01-01', '2026-01-01', 'main', 'sha', 'text-generation', "
            "'transformers', 'mit', '[]', '{}', NULL, 1, 'filesystem', 1, NULL, "
            "'primary', NULL)"
        )
        connection.execute(
            "INSERT INTO owned_repositories VALUES ('own-1', 'u-1', 'me/upload', "
            "'', 'private', 'ready', '2026-01-01', '2026-01-01')"
        )
        connection.execute(
            "INSERT INTO local_models VALUES ('me/upload', 'me/upload', 5, 1, "
            "'2026-01-01', NULL, NULL, NULL, NULL, NULL, NULL, '[]', '{}', "
            "'https://huggingface.co/me/upload', 0, 'filesystem', 1, NULL, "
            "'primary', NULL)"
        )
        connection.execute(
            "INSERT INTO watched_models VALUES ('w-1', 'u-1', 'acme/rocket', '{}', "
            "'sha', 'sha', NULL, NULL, '2026-01-01', '2026-01-01')"
        )
        connection.execute(
            "INSERT INTO saved_models VALUES ('s-1', 'u-1', 'acme/rocket', '', "
            "'{}', '2026-01-01', '2026-01-01')"
        )
        connection.execute(
            "INSERT INTO model_notes VALUES ('n-1', 'acme/rocket', 'u-1', "
            "'pin me', 1, 0, '2026-01-01', '2026-01-01')"
        )
        connection.execute(
            "INSERT INTO model_card_snapshots VALUES ('acme/rocket', 'sha', "
            "'card', '2026-01-01')"
        )
        connection.execute(
            "INSERT INTO downloads VALUES ('d-1', 'acme/rocket', 'main', "
            "'complete', 100, 100, 100, 0, NULL, '/tmp/x', '{}', '{}', "
            "'2026-01-01', '2026-01-01', '2026-01-01', 'u-1', 0, NULL)"
        )
        connection.execute(
            "INSERT INTO runtime_jobs VALUES ('j-1', 'target-1', 'vllm-1', "
            "'vllm', 'acme/rocket', 'rocket', NULL, 'loading', 100, 0, 0, '', "
            "NULL, '2026-01-01', '2026-01-01', NULL, 'u-1')"
        )
        connection.commit()
    finally:
        connection.close()


def test_new_library_does_not_create_retired_job_table(tmp_path: Path):
    database = Database(tmp_path / "library.sqlite3")
    database.initialize()
    with database.connect() as connection:
        assert connection.execute("PRAGMA table_info(runtime_jobs)").fetchall() == []


def test_legacy_database_migrates_preserving_rows(tmp_path: Path):
    path = tmp_path / "library.sqlite3"
    _legacy_database(path)
    database = Database(path)
    database.initialize()

    rocket = database.get_local_model("acme/rocket")
    assert rocket is not None
    assert rocket["source"] == "huggingface"
    upload = database.get_local_model("me/upload", source="user-upload")
    assert upload is not None
    assert upload["size_bytes"] == 5
    assert database.get_local_model("me/upload") is None or (
        database.get_local_model("me/upload", source="huggingface") is None
    )
    assert database.get_watched_model("u-1", "acme/rocket")["source"] == "huggingface"
    assert database.get_saved_model("u-1", "acme/rocket")["source"] == "huggingface"
    assert database.get_card_snapshot("acme/rocket", "sha")["source"] == "huggingface"
    downloads = database.get_download("d-1")
    assert downloads["source"] == "huggingface"
    # Retired engine jobs stay intact, even for a pre-source database.
    with database.connect() as connection:
        old_job = connection.execute("SELECT * FROM runtime_jobs WHERE id = 'j-1'").fetchone()
        assert old_job["status"] == "loading"
        assert old_job["target_name"] == "vllm-1"
        assert "source" not in old_job.keys()


def test_migrated_database_accepts_same_repo_from_two_sources(tmp_path: Path):
    path = tmp_path / "library.sqlite3"
    _legacy_database(path)
    database = Database(path)
    database.initialize()

    database.upsert_local_model({
        "source": "modelscope",
        "repo_id": "acme/rocket",
        "relative_path": "modelscope/acme/rocket",
        "size_bytes": 7,
        "file_count": 1,
        "modified_at": "2026-01-02",
        "downloaded_at": None,
        "revision": "master",
        "sha": "ms-sha",
        "pipeline_tag": None,
        "library_name": None,
        "license": None,
        "tags_json": "[]",
        "config_json": "{}",
        "source_url": "https://modelscope.cn/acme/rocket",
        "managed": 1,
        "storage_backend": "filesystem",
        "cached": 1,
        "remote_uri": None,
        "location": "primary",
        "parameter_count": None,
    })
    hf_copy = database.get_local_model("acme/rocket")
    ms_copy = database.get_local_model("acme/rocket", source="modelscope")
    assert hf_copy["sha"] == "sha"
    assert ms_copy["sha"] == "ms-sha"

    database.create_watched_model({
        "id": "w-2",
        "user_id": "u-1",
        "source": "modelscope",
        "repo_id": "acme/rocket",
        "metadata_json": "{}",
        "last_seen_sha": "ms-sha",
        "upstream_sha": None,
        "changed_at": None,
        "checked_at": None,
        "created_at": "2026-01-02",
        "updated_at": "2026-01-02",
    })
    assert len(database.find_watched_models("u-1", "acme/rocket")) == 2

    notes = database.list_model_notes("acme/rocket", "u-1", source="modelscope")
    assert notes == []
    assert len(database.list_model_notes("acme/rocket", "u-1", source="huggingface")) == 1


def test_migration_is_idempotent(tmp_path: Path):
    path = tmp_path / "library.sqlite3"
    _legacy_database(path)
    Database(path).initialize()
    database = Database(path)
    database.initialize()
    rocket = database.get_local_model("acme/rocket")
    assert rocket["source"] == "huggingface"


def test_indexer_records_manifest_source(tmp_path: Path):
    import json as _json

    from app.indexer import LocalModelIndexer

    storage = tmp_path / "models"
    data = tmp_path / "data"
    model = storage / "acme" / "rocket"
    model.mkdir(parents=True)
    (model / "config.json").write_text(_json.dumps({"model_type": "tiny"}), encoding="utf-8")
    (model / "model.safetensors").write_bytes(b"weights")
    (model / ".modelmanifest.json").write_text(
        _json.dumps({
            "status": "complete",
            "repo_id": "acme/rocket",
            "source": "modelscope",
            "revision": "master",
            "sha": "ms-sha",
        }),
        encoding="utf-8",
    )

    settings = config_module.Settings(model_storage=storage, data_dir=data)
    database = Database(settings.database_path)
    database.initialize()
    LocalModelIndexer(settings, database).scan()

    row = database.get_local_model("acme/rocket", source="modelscope")
    assert row is not None
    assert row["sha"] == "ms-sha"
    assert database.get_local_model("acme/rocket") is None


def test_indexer_falls_back_to_huggingface_for_unknown_source(tmp_path: Path):
    import json as _json

    from app.indexer import LocalModelIndexer

    storage = tmp_path / "models"
    data = tmp_path / "data"
    model = storage / "acme" / "odd"
    model.mkdir(parents=True)
    (model / "config.json").write_text("{}", encoding="utf-8")
    (model / "model.safetensors").write_bytes(b"weights")
    (model / ".modelmanifest.json").write_text(
        _json.dumps({
            "status": "complete",
            "repo_id": "acme/odd",
            "source": "not a valid source id",
            "sha": "whatever",
        }),
        encoding="utf-8",
    )

    settings = config_module.Settings(model_storage=storage, data_dir=data)
    database = Database(settings.database_path)
    database.initialize()
    LocalModelIndexer(settings, database).scan()

    row = database.get_local_model("acme/odd")
    assert row is not None
    assert row["source"] == "huggingface"


def test_health_lists_sources_without_secrets(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["primary_source"] == "huggingface"
    sources = {entry["id"]: entry for entry in payload["sources"]}
    assert sources["huggingface"]["enabled"] is True
    assert sources["modelscope"]["enabled"] is False
    assert "token_configured" in sources["huggingface"]
