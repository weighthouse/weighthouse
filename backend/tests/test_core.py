import json
import sqlite3
from io import BytesIO
from pathlib import Path

import httpx

import pytest

from app.brand import BRAND
from app.auth import AuthService, verify_password
from app.config import Settings, validate_repo_id
from app.database import Database, _postgres_query
from app.library_files import LEGACY_DB_FILENAME
from app.downloads import DownloadManager
from app.hub_service import HubService, parse_gguf_range, validate_gguf_filename
from app.indexer import LocalModelIndexer
from app.manifests import (
    LEGACY_MANIFEST_FILENAME,
    MANIFEST_FILENAME,
    read_manifest,
    write_manifest,
)
from app.storage import FilesystemModelStorage, S3ModelStorage
from app.uploads import UploadManager, validate_upload_path

class FakeS3Client:
    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.uploads: list[str] = []

    def get_paginator(self, operation: str):
        assert operation == "list_objects_v2"
        return self

    def paginate(self, *, Bucket: str, Prefix: str):
        return [
            {
                "Contents": [
                    {
                        "Key": key,
                        "Size": len(value),
                        "LastModified": "2026-07-24T12:00:00+00:00",
                    }
                    for key, value in sorted(self.objects.items())
                    if key.startswith(Prefix)
                ]
            }
        ]

    def list_objects_v2(self, *, Bucket: str, Prefix: str, MaxKeys: int):
        contents = [
            {"Key": key}
            for key in sorted(self.objects)
            if key.startswith(Prefix)
        ][:MaxKeys]
        return {"Contents": contents}

    def upload_file(self, filename: str, bucket: str, key: str, **kwargs):
        self.objects[key] = Path(filename).read_bytes()
        self.uploads.append(key)

    def download_file(self, bucket: str, key: str, filename: str, **kwargs):
        Path(filename).write_bytes(self.objects[key])

    def delete_objects(self, *, Bucket: str, Delete: dict):
        for item in Delete["Objects"]:
            self.objects.pop(item["Key"], None)
        return {}

    def get_object(self, *, Bucket: str, Key: str):
        if Key not in self.objects:
            raise KeyError(Key)
        return {"Body": BytesIO(self.objects[Key])}

def test_repo_id_validation_rejects_path_traversal():
    assert validate_repo_id("google/gemma-2b") == "google/gemma-2b"
    for value in ("../etc", "owner/../../secret", "single-name", "/absolute/model", "owner/model/extra"):
        with pytest.raises(ValueError):
            validate_repo_id(value)

def test_gguf_range_validation_is_bounded_and_path_safe():
    assert validate_gguf_filename("Q4/model-00001-of-00002.gguf") == (
        "Q4/model-00001-of-00002.gguf"
    )
    assert parse_gguf_range("bytes=0-1999999") == (0, 1_999_999)

    for filename in ("../model.gguf", "/model.gguf", "folder\\..\\model.gguf", "model.bin"):
        with pytest.raises(ValueError):
            validate_gguf_filename(filename)
    for range_header in (
        None,
        "bytes=0-1,3-4",
        "bytes=10-9",
        "bytes=0-2100000",
        "bytes=49000000-50000000",
    ):
        with pytest.raises(ValueError):
            parse_gguf_range(range_header)

def test_hub_service_proxies_only_the_requested_gguf_range(tmp_path: Path):
    settings = Settings(
        model_storage=(tmp_path / "models").resolve(),
        data_dir=(tmp_path / "data").resolve(),
        hf_token="read-token",
    )
    service = HubService(settings)
    hf = service.adapter_for("huggingface")
    hf.range_client.close()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/acme/model/resolve/main/Q4/model.gguf")
        assert request.headers["Range"] == "bytes=0-3"
        assert request.headers["Authorization"] == "Bearer read-token"
        assert request.headers["Accept-Encoding"] == "identity"
        return httpx.Response(
            206,
            content=b"GGUF",
            headers={"Content-Range": "bytes 0-3/100"},
        )

    hf.range_client = httpx.Client(
        transport=httpx.MockTransport(handler),
        follow_redirects=True,
    )
    try:
        result = service.read_gguf_range(
            "acme/model", "Q4/model.gguf", "main", "bytes=0-3"
        )
    finally:
        service.close()

    assert result["status_code"] == 206
    assert result["content"] == b"GGUF"
    assert result["headers"]["Content-Range"] == "bytes 0-3/100"
    assert result["headers"]["Cache-Control"] == "private, max-age=3600"

def test_database_target_defaults_to_sqlite_and_accepts_postgresql(tmp_path: Path):
    sqlite_settings = Settings(data_dir=(tmp_path / "data").resolve())
    assert sqlite_settings.database_target == sqlite_settings.database_path
    assert Database(sqlite_settings.database_target).backend == "sqlite"

    postgres_url = f"postgresql://{BRAND.slug}:secret@postgres:5432/{BRAND.slug}"
    postgres_settings = Settings(
        data_dir=(tmp_path / "data").resolve(),
        database_url=postgres_url,
    )
    assert postgres_settings.database_target == postgres_url
    assert Database(postgres_settings.database_target).backend == "postgresql"

def test_postgresql_query_adapter_handles_positional_and_named_parameters():
    assert _postgres_query("SELECT * FROM users WHERE id = ?", ("owner",)) == (
        "SELECT * FROM users WHERE id = %s"
    )
    assert _postgres_query(
        "UPDATE users SET display_name = :display_name WHERE id = :id",
        {"display_name": "Owner", "id": "owner"},
    ) == (
        "UPDATE users SET display_name = %(display_name)s WHERE id = %(id)s"
    )

def test_indexer_discovers_manually_copied_model(tmp_path: Path):
    storage = tmp_path / "models"
    data = tmp_path / "data"
    model = storage / "huggingface" / "acme" / "tiny-model"
    model.mkdir(parents=True)
    (model / "config.json").write_text(
        json.dumps({"model_type": "llama", "architectures": ["LlamaForCausalLM"]}),
        encoding="utf-8",
    )
    (model / "model.safetensors").write_bytes(b"safe-weights")

    settings = Settings(model_storage=storage.resolve(), data_dir=data.resolve())
    database = Database(settings.database_path)
    database.initialize()
    indexer = LocalModelIndexer(settings, database)

    result = indexer.scan()

    assert result["count"] == 1
    indexed = database.get_local_model("acme/tiny-model")
    assert indexed is not None
    assert indexed["relative_path"] == "huggingface/acme/tiny-model"
    assert indexed["config"]["model_type"] == "llama"
    assert indexed["managed"] is False

def test_indexer_captures_gguf_parameter_count(tmp_path: Path):
    import struct

    storage = tmp_path / "models"
    data = tmp_path / "data"
    gguf_dir = storage / "huggingface" / "acme" / "counted-gguf"
    gguf_dir.mkdir(parents=True)
    header = b"GGUF" + struct.pack("<I", 3) + struct.pack("<Q", 0) + struct.pack("<Q", 1)
    key = b"general.size"
    kv = struct.pack("<Q", len(key)) + key + struct.pack("<I", 10) + struct.pack("<Q", 4_987_654_321)
    (gguf_dir / "model-Q4_K_M.gguf").write_bytes(header + kv)
    (gguf_dir / "README.md").write_text("# counted", encoding="utf-8")

    plain_dir = storage / "huggingface" / "acme" / "no-count"
    plain_dir.mkdir(parents=True)
    (plain_dir / "config.json").write_text("{}", encoding="utf-8")
    (plain_dir / "model.safetensors").write_bytes(b"weights")

    settings = Settings(model_storage=storage.resolve(), data_dir=data.resolve())
    database = Database(settings.database_path)
    database.initialize()
    LocalModelIndexer(settings, database).scan()

    counted = database.get_local_model("acme/counted-gguf")
    assert counted["parameter_count"] == 4_987_654_321
    plain = database.get_local_model("acme/no-count")
    assert plain["parameter_count"] is None

def test_indexer_marks_pickle_compatible_files(tmp_path: Path):
    storage = tmp_path / "models"
    data = tmp_path / "data"
    model = storage / "unsafe" / "legacy"
    model.mkdir(parents=True)
    (model / "config.json").write_text("{}", encoding="utf-8")
    (model / "pytorch_model.bin").write_bytes(b"not-executed")

    settings = Settings(model_storage=storage.resolve(), data_dir=data.resolve())
    database = Database(settings.database_path)
    database.initialize()
    indexer = LocalModelIndexer(settings, database)
    indexer.scan()

    details = indexer.files_for_model("unsafe/legacy")
    assert details is not None
    assert details["unsafe_file_count"] == 1
    assert details["files"][0]["unsafe_serialization"] is True

def test_indexer_fails_closed_for_upload_without_ownership_metadata(tmp_path: Path):
    storage = (tmp_path / "models").resolve()
    model = storage / "former-owner" / "private-model"
    model.mkdir(parents=True)
    (model / "config.json").write_text("{}", encoding="utf-8")
    # This fixture intentionally uses the legacy upstream manifest name:
    # decision D9 keeps those readable, and the failed-ownership path below
    # proves the indexer still honors the metadata it carries.
    (model / LEGACY_MANIFEST_FILENAME).write_text(
        json.dumps(
            {
                "status": "complete",
                "repo_id": "former-owner/private-model",
                "source": "user-upload",
                "owner_id": "missing-user",
            }
        ),
        encoding="utf-8",
    )
    settings = Settings(
        model_storage=storage,
        data_dir=(tmp_path / "data").resolve(),
    )
    database = Database(settings.database_path)
    database.initialize()
    indexer = LocalModelIndexer(settings, database)

    result = indexer.scan()

    assert result["count"] == 0
    assert database.get_local_model("former-owner/private-model") is None

def test_indexer_keeps_reading_legacy_upstream_manifests(tmp_path: Path):
    storage = (tmp_path / "models").resolve()
    model = storage / "acme" / "legacy"
    model.mkdir(parents=True)
    (model / "config.json").write_text("{}", encoding="utf-8")
    (model / "model.safetensors").write_bytes(b"weights")
    (model / LEGACY_MANIFEST_FILENAME).write_text(
        json.dumps(
            {
                "status": "complete",
                "repo_id": "acme/legacy",
                "revision": "main",
                "sha": "abc123",
                "downloaded_at": "2026-07-24T12:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    settings = Settings(
        model_storage=storage,
        data_dir=(tmp_path / "data").resolve(),
    )
    database = Database(settings.database_path)
    database.initialize()

    result = LocalModelIndexer(settings, database).scan()

    assert result["count"] == 1
    indexed = database.get_local_model("acme/legacy")
    assert indexed is not None
    assert indexed["managed"] is True
    assert indexed["sha"] == "abc123"

def test_manifest_write_upgrades_directory_to_current_name(tmp_path: Path):
    directory = tmp_path / "acme" / "tiny"
    directory.mkdir(parents=True)
    legacy = directory / LEGACY_MANIFEST_FILENAME
    legacy.write_text('{"status": "complete"}', encoding="utf-8")

    path = write_manifest(directory, {"status": "complete"})

    assert path == directory / MANIFEST_FILENAME
    assert not legacy.exists()
    manifest = read_manifest(directory)
    assert manifest["status"] == "complete"
    assert manifest["schema_version"] == 2
    assert read_manifest(directory / "does-not-exist") == {}

def test_cancelled_download_keeps_partial_files_and_resume_metadata(tmp_path: Path):
    storage = tmp_path / "models"
    data = tmp_path / "data"
    target = storage / "acme" / "large-model"
    target.mkdir(parents=True)
    (target / "weights.safetensors.incomplete").write_bytes(b"partial-data")

    settings = Settings(model_storage=storage.resolve(), data_dir=data.resolve())
    database = Database(settings.database_path)
    database.initialize()
    created = "2026-07-23T12:00:00+00:00"
    database.create_download(
        {
            "id": "cancel-me",
            "repo_id": "acme/large-model",
            "revision": "main",
            "status": "downloading",
            "total_bytes": 100,
            "downloaded_bytes": 0,
            "progress": 0,
            "speed_bps": 0,
            "error": None,
            "target_path": str(target),
            "payload_json": json.dumps({"mode": "full"}),
            "metadata_json": "{}",
            "created_at": created,
            "updated_at": created,
            "completed_at": None,
        }
    )
    manager = DownloadManager(settings, database, object(), object())

    class RunningProcess:
        def __init__(self):
            self.terminated = False

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

    process = RunningProcess()
    manager._processes["cancel-me"] = process  # type: ignore[assignment]

    cancelled = manager.cancel("cancel-me")
    manager.shutdown()

    assert cancelled is not None
    assert process.terminated is True
    assert cancelled["status"] == "cancelled"
    assert cancelled["downloaded_bytes"] >= len(b"partial-data")
    assert (target / "weights.safetensors.incomplete").is_file()
    manifest = json.loads((target / MANIFEST_FILENAME).read_text(encoding="utf-8"))
    assert manifest["status"] == "cancelled"

def test_completed_download_syncs_durable_storage_before_indexing(tmp_path: Path):
    storage = (tmp_path / "models").resolve()
    settings = Settings(
        model_storage=storage,
        data_dir=(tmp_path / "data").resolve(),
    )
    settings.ensure_directories()
    database = Database(settings.database_path)
    database.initialize()
    indexer = LocalModelIndexer(settings, database)

    class Hub:
        @staticmethod
        def model_details(repo_id: str, revision: str, **kwargs):
            return {
                "total_bytes": 7,
                "files": [{"path": "model.safetensors", "size": 7}],
                "source_url": "https://huggingface.co/acme/tiny",
                "sha": "abc123",
                "pipeline_tag": "text-generation",
                "library_name": "transformers",
                "license": "mit",
                "tags": ["transformers"],
                "gated": False,
            }

    class DurableStorage(FilesystemModelStorage):
        def __init__(self, configured_settings: Settings):
            super().__init__(configured_settings)
            self.synced: list[str] = []

        def sync_repository(self, repo_id: str, root: Path, **kwargs):
            manifest = json.loads(
                (root / MANIFEST_FILENAME).read_text(encoding="utf-8")
            )
            assert manifest["status"] == "complete"
            self.synced.append(repo_id)
            return "s3://model-bucket/models/acme/tiny"

    durable = DurableStorage(settings)
    manager = DownloadManager(settings, database, Hub(), indexer, durable)
    created = "2026-07-24T12:00:00+00:00"
    database.create_download(
        {
            "id": "complete-me",
            "repo_id": "acme/tiny",
            "revision": "main",
            "status": "queued",
            "total_bytes": 0,
            "downloaded_bytes": 0,
            "progress": 0,
            "speed_bps": 0,
            "error": None,
            "target_path": str(storage / "acme" / "tiny"),
            "payload_json": "{}",
            "metadata_json": "{}",
            "created_at": created,
            "updated_at": created,
            "completed_at": None,
        }
    )

    def write_snapshot(download_id, download, target, cancel_event):
        (target / "model.safetensors").write_bytes(b"weights")

    manager._download_snapshot = write_snapshot  # type: ignore[method-assign]
    manager._run("complete-me")
    manager.shutdown()

    assert durable.synced == ["acme/tiny"]
    assert database.get_download("complete-me")["status"] == "complete"
    assert database.get_local_model("acme/tiny") is not None

def test_accounts_use_scrypt_and_separate_saved_libraries(tmp_path: Path):
    settings = Settings(
        model_storage=(tmp_path / "models").resolve(),
        data_dir=(tmp_path / "data").resolve(),
        accounts_enabled=True,
    )
    database = Database(settings.database_path)
    database.initialize()
    service = AuthService(settings, database)

    owner = service.create_user("owner", "NAS Owner", "correct horse battery", "admin")
    member = service.create_user("member", "Model Curator", "another secure phrase", "member")

    secret = database.get_user_by_username("owner")
    assert secret is not None
    assert secret["password_hash"].startswith("scrypt$")
    assert verify_password("correct horse battery", secret["password_hash"]) is True
    assert verify_password("incorrect", secret["password_hash"]) is False
    raw_session, _ = service.create_session(owner["id"])
    service.change_password(
        owner["id"],
        "correct horse battery",
        "replacement secure phrase",
        raw_session,
    )
    changed = database.get_user_by_username("owner")
    assert changed is not None
    assert verify_password("correct horse battery", changed["password_hash"]) is False
    assert verify_password("replacement secure phrase", changed["password_hash"]) is True

    saved_at = "2026-07-24T12:00:00+00:00"
    database.save_model(
        {
            "id": "saved-owner",
            "user_id": owner["id"],
            "repo_id": "acme/private-model",
            "note": "Keep for the vision rig",
            "metadata_json": json.dumps({"pipeline_tag": "image-text-to-text"}),
            "created_at": saved_at,
            "updated_at": saved_at,
        },
        [],
    )
    assert database.saved_repo_ids(owner["id"]) == {"acme/private-model"}
    assert database.saved_repo_ids(member["id"]) == set()

def test_accounts_disabled_keeps_single_user_compatibility(tmp_path: Path):
    settings = Settings(
        model_storage=(tmp_path / "models").resolve(),
        data_dir=(tmp_path / "data").resolve(),
        accounts_enabled=False,
    )
    database = Database(settings.database_path)
    database.initialize()
    service = AuthService(settings, database)
    service.ensure_local_user()

    session = service.session(None)
    assert session is not None
    assert session["user"]["id"] == "local"
    assert session["user"]["role"] == "admin"
    assert "password_hash" not in session["user"]
    assert service.verify_csrf(session, None) is True

def test_database_migrates_existing_download_history(tmp_path: Path):
    database_path = tmp_path / "data" / LEGACY_DB_FILENAME
    database_path.parent.mkdir(parents=True)
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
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
                completed_at TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO downloads (
                id, repo_id, revision, status, created_at, updated_at
            ) VALUES ('legacy', 'acme/model', 'main', 'complete', 'now', 'now')
            """
        )

    database = Database(database_path)
    database.initialize()

    with database.connect() as connection:
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(downloads)").fetchall()
        }
    assert "user_id" in columns
    legacy = database.get_download("legacy")
    assert legacy is not None
    assert legacy["repo_id"] == "acme/model"
    assert legacy["user_id"] is None

def test_database_migrates_local_models_for_s3_cache_state(tmp_path: Path):
    database_path = tmp_path / "data" / LEGACY_DB_FILENAME
    database_path.parent.mkdir(parents=True)
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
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
                managed INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        connection.execute(
            """
            INSERT INTO local_models (
                repo_id, relative_path, modified_at
            ) VALUES ('acme/model', 'acme/model', 'now')
            """
        )

    database = Database(database_path)
    database.initialize()

    legacy = database.get_local_model("acme/model")
    assert legacy is not None
    assert legacy["storage_backend"] == "filesystem"
    assert legacy["cached"] is True
    assert legacy["remote_uri"] is None

def test_chunked_upload_is_confined_owned_and_indexed(tmp_path: Path):
    storage = (tmp_path / "models").resolve()
    data = (tmp_path / "data").resolve()
    settings = Settings(
        model_storage=storage,
        data_dir=data,
        model_storage_backend="s3",
        s3_bucket="model-bucket",
        accounts_enabled=True,
        upload_chunk_mb=1,
        max_upload_size_gb=1,
    )
    settings.ensure_directories()
    database = Database(settings.database_path)
    database.initialize()
    auth = AuthService(settings, database)
    owner = auth.create_user("owner", "Owner", "correct horse battery", "admin")
    member = auth.create_user("member", "Member", "another secure phrase", "member")
    indexer = LocalModelIndexer(settings, database)
    fake_s3 = FakeS3Client()
    model_storage = S3ModelStorage(settings, client=fake_s3)
    manager = UploadManager(settings, database, indexer, model_storage)

    repository = manager.create_repository(
        owner, "tiny-upload", "Private test repository", "private"
    )
    first = manager.upload_chunk(
        repository["repo_id"], owner["id"], "config.json", 0, 22, b'{"model_type":"tiny"'
    )
    assert first == {"offset": 20, "complete": False, "path": "config.json"}
    with pytest.raises(RuntimeError):
        manager.upload_chunk(
            repository["repo_id"], owner["id"], "config.json", 0, 22, b"{}"
        )
    complete = manager.upload_chunk(
        repository["repo_id"], owner["id"], "config.json", 20, 22, b"}\n"
    )
    assert complete["complete"] is True
    empty = manager.upload_chunk(
        repository["repo_id"], owner["id"], "empty.marker", 0, 0, b""
    )
    assert empty["complete"] is True
    finalized = manager.finalize(repository["repo_id"], owner["id"])
    assert finalized["status"] == "ready"
    manifest = json.loads(
        (storage / "user-upload" / repository["repo_id"] / MANIFEST_FILENAME).read_text(encoding="utf-8")
    )
    assert manifest["file_count"] == 3
    indexed_model = database.get_local_model(repository["repo_id"], source="user-upload")
    assert indexed_model is not None
    assert indexed_model["storage_backend"] == "s3"
    assert indexed_model["cached"] is True
    assert (
        f"models/.sources/user-upload/{repository['repo_id']}/{MANIFEST_FILENAME}"
        in fake_s3.objects
    )
    assert database.get_visible_local_model(owner["id"], repository["repo_id"]) is not None
    assert database.get_visible_local_model(member["id"], repository["repo_id"]) is None

    manager.update_repository(
        repository["repo_id"], owner["id"], "Shared test repository", "shared"
    )
    assert database.get_visible_local_model(member["id"], repository["repo_id"]) is not None
    with pytest.raises(ValueError):
        manager.delete_repository(repository["repo_id"], owner["id"], "wrong/name")
    manager.delete_repository(
        repository["repo_id"], owner["id"], repository["repo_id"]
    )
    assert not (storage / "user-upload" / repository["repo_id"]).exists()
    assert not any(
        key.startswith(f"models/.sources/user-upload/{repository['repo_id']}/")
        for key in fake_s3.objects
    )
    assert database.get_owned_repository(repository["repo_id"]) is None

    for value in (
        "../secret",
        "/absolute/file",
        ".git/config",
        MANIFEST_FILENAME,
        LEGACY_MANIFEST_FILENAME,
    ):
        with pytest.raises(ValueError):
            validate_upload_path(value)

def test_s3_storage_sync_discover_evict_and_restore(tmp_path: Path):
    storage = (tmp_path / "models").resolve()
    settings = Settings(
        model_storage=storage,
        data_dir=(tmp_path / "data").resolve(),
        model_storage_backend="s3",
        s3_bucket="model-bucket",
        s3_prefix="library",
    )
    root = storage / "huggingface" / "acme" / "tiny"
    root.mkdir(parents=True)
    (root / "config.json").write_text(
        json.dumps({"model_type": "llama", "architectures": ["TinyLM"]}),
        encoding="utf-8",
    )
    (root / "model.safetensors").write_bytes(b"weights")
    (root / MANIFEST_FILENAME).write_text(
        json.dumps(
            {
                "status": "complete",
                "repo_id": "acme/tiny",
                "downloaded_at": "2026-07-24T12:00:00+00:00",
                "total_bytes": 7,
                "file_count": 3,
            }
        ),
        encoding="utf-8",
    )
    fake = FakeS3Client()
    fake.objects["library/.sources/huggingface/acme/tiny/obsolete.bin"] = b"old"
    model_storage = S3ModelStorage(
        settings,
        client=fake,
        transfer_config=object(),
    )

    uri = model_storage.sync_repository("acme/tiny", root)

    assert uri == "s3://model-bucket/library/.sources/huggingface/acme/tiny"
    assert "library/.sources/huggingface/acme/tiny/obsolete.bin" not in fake.objects
    assert fake.uploads[-1] == f"library/.sources/huggingface/acme/tiny/{MANIFEST_FILENAME}"
    remote_manifest = json.loads(fake.objects[fake.uploads[-1]])
    assert remote_manifest["storage_backend"] == "s3"
    assert remote_manifest["config"]["model_type"] == "llama"
    discovered = model_storage.discover_repositories()
    assert len(discovered) == 1
    assert discovered[0]["repo_id"] == "acme/tiny"
    assert discovered[0]["cached"] is True
    assert model_storage.health()["connected"] is True

    model_storage.evict_repository_cache("acme/tiny")
    assert not root.exists()
    assert model_storage.discover_repositories()[0]["cached"] is False

    restored = model_storage.restore_repository("acme/tiny")
    assert restored == root
    assert (root / "model.safetensors").read_bytes() == b"weights"
    assert json.loads((root / MANIFEST_FILENAME).read_text(encoding="utf-8"))[
        "status"
    ] == "complete"

def test_s3_restore_rejects_traversal_keys(tmp_path: Path):
    settings = Settings(
        model_storage=(tmp_path / "models").resolve(),
        data_dir=(tmp_path / "data").resolve(),
        model_storage_backend="s3",
        s3_bucket="model-bucket",
    )
    fake = FakeS3Client()
    manifest = json.dumps({"status": "complete", "repo_id": "acme/tiny"}).encode()
    fake.objects[f"models/acme/tiny/{MANIFEST_FILENAME}"] = manifest
    fake.objects["models/acme/tiny/../escape.bin"] = b"nope"
    model_storage = S3ModelStorage(settings, client=fake)

    with pytest.raises(ValueError, match="escapes"):
        model_storage.restore_repository("acme/tiny")

    assert not (tmp_path / "models" / "acme" / "escape.bin").exists()


def test_s3_same_id_lifecycle_is_source_scoped(tmp_path):
    settings = Settings(model_storage=tmp_path, s3_bucket="bucket", s3_prefix="")
    fake = FakeS3Client()
    store = S3ModelStorage(settings, client=fake)
    repo = "acme/tiny"
    sources = ["huggingface", "modelscope", "campus-mirror", "user-upload"]
    for source in sources:
        root = tmp_path / source / repo
        root.mkdir(parents=True)
        (root / MANIFEST_FILENAME).write_text(json.dumps({
            "repo_id": repo, "source": source, "status": "complete"
        }))
        (root / f"{source}.bin").write_text(source)
        assert store.sync_repository(repo, root, source=source) == (
            f"s3://bucket/.sources/{source}/{repo}"
        )

    assert {r["source"] for r in store.discover_repositories()} == set(sources)
    for source in sources:
        store.evict_repository_cache(repo, source=source)
        assert {f["path"] for f in store.list_repository_files(repo, source=source)["files"]} == {
            MANIFEST_FILENAME, f"{source}.bin"
        }
        root = store.restore_repository(repo, source=source)
        assert (root / f"{source}.bin").read_text() == source
        store.delete_repository(repo, source=source)
        assert store.repository_manifest(repo, source=source) is None
    assert not fake.objects


@pytest.mark.parametrize("old_source", [None, "modelscope", "user-upload"])
def test_s3_flat_copies_require_matching_identity_and_never_shadow_new_sync(tmp_path, old_source):
    repo = "acme/tiny"
    source = old_source or "huggingface"
    other = "huggingface" if old_source else "modelscope"
    fake = FakeS3Client()
    store = S3ModelStorage(Settings(model_storage=tmp_path, s3_bucket="bucket"), client=fake)
    manifest = {"status": "complete", "repo_id": repo}
    if old_source:
        manifest["source"] = old_source
    fake.objects[f"models/{repo}/{LEGACY_MANIFEST_FILENAME}"] = json.dumps(manifest).encode()
    fake.objects[f"models/{repo}/weights"] = b"legacy"
    # An owner name may itself be a source id.
    fake.objects["models/huggingface/acme/other"] = b"unrelated"
    before = fake.objects.copy()
    assert store.list_repository_files(repo, source=other) is None
    with pytest.raises(FileNotFoundError):
        store.restore_repository(repo, source=other)
    with pytest.raises(ValueError, match="complete copy"):
        store.evict_repository_cache(repo, source=other)
    store.delete_repository(repo, source=other)
    assert fake.objects == before
    assert store.discover_repositories()[0]["source"] == source
    root = store.restore_repository(repo, source=source)
    assert (root / "weights").read_bytes() == b"legacy"
    (root / "weights").write_bytes(b"updated")
    uri = store.sync_repository(repo, root, source=source)
    assert [r["remote_uri"] for r in store.discover_repositories()] == [uri]
    assert fake.objects[f"models/{repo}/weights"] == b"legacy"
    store.evict_repository_cache(repo, source=source)
    store.restore_repository(repo, source=source)
    assert (root / "weights").read_bytes() == b"updated"
    store.delete_repository(repo, source=source)
    assert fake.objects == {"models/huggingface/acme/other": b"unrelated"}


def test_s3_rejects_source_mismatch(tmp_path):
    store = S3ModelStorage(Settings(model_storage=tmp_path, s3_bucket="bucket"), client=FakeS3Client())
    root = tmp_path / "modelscope/acme/tiny"
    root.mkdir(parents=True)
    payload = json.dumps({"status": "complete", "repo_id": "acme/tiny", "source": "huggingface"})
    (root / MANIFEST_FILENAME).write_text(payload)
    with pytest.raises(ValueError, match="source"):
        store.sync_repository("acme/tiny", root, source="modelscope")
    store.client.objects[f"models/.sources/modelscope/acme/tiny/{MANIFEST_FILENAME}"] = payload.encode()
    assert store.discover_repositories() == []
    assert store.repository_manifest("acme/tiny", source="modelscope") is None
