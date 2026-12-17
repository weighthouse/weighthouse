"""No single revision describes a copy while a tracked update is incomplete."""

from app.database import Database
from app.manifests import read_manifest, write_manifest
from app.watch import build_watch_payload

from test_notes_routes import _record
from test_updates import _manifest, _update_manager


def test_selective_update_restores_pin_only_after_last_outstanding_file(tmp_path):
    manager, wait, target, dry_run = _update_manager(tmp_path, [
        {"path": "model.safetensors", "size": 110, "blob_id": "blob-w-new"},
        {"path": "tokenizer.model", "size": 20, "blob_id": "blob-t-old"},
        {"path": "added.bin", "size": 10, "blob_id": "blob-added"},
    ])
    target.mkdir(parents=True)
    write_manifest(target, _manifest(resolved_sha="sha-old"))
    (target / "model.safetensors").write_bytes(b"old")
    # tokenizer.model is missing even though its blob did not change.
    manager.indexer.index_path(target)
    watch = {"repo_id": "acme/tiny", "created_at": "now", "upstream_sha": "sha-new"}

    def snapshot(download_id, download, target, cancel_event):
        for item in download["payload"]["plan"]["selection"]["files"]:
            (target / item["path"]).write_bytes(b"new")

    manager._download_snapshot = snapshot

    def apply(path):
        dry_run([path])
        job = manager.queue("acme/tiny", "sha-new", "custom", custom_include=[path], update_merge=True)
        result = wait(job["id"])
        assert result["status"] == "complete", result["error"]
        manager.indexer.scan()
        copy = manager.database.get_local_model("acme/tiny")
        manifest = read_manifest(target)
        assert manifest["update"]["from_sha"] == "sha-old"
        assert manifest["update"]["to_sha"] == "sha-new"
        return manifest, copy, build_watch_payload(watch, copy)

    try:
        for path, pending in [
            ("model.safetensors", ["added.bin", "tokenizer.model"]),
            ("added.bin", ["tokenizer.model"]),
        ]:
            manifest, copy, row = apply(path)
            assert manifest["update"]["pending_paths"] == pending
            for field in ("sha", "revision", "requested_revision", "resolved_sha"):
                assert manifest[field] is None
            assert copy["sha"] is None
            assert row["copy_sha"] is None
            assert row["copy"]["partial_update"] is True
            assert row["update_available"] is True  # no poll required

        manifest, copy, row = apply("tokenizer.model")
        assert manifest["update"]["pending_paths"] == []
        assert manifest["sha"] == manifest["resolved_sha"] == copy["sha"] == "sha-new"
        assert row["copy"]["partial_update"] is False
        assert row["update_available"] is False
    finally:
        manager.shutdown()


def test_partial_update_index_upgrade_preserves_existing_rows(audit_target):
    database = Database(audit_target)
    database.initialize()
    record = _record("acme/tiny")
    database.upsert_local_model(record)
    with database.connect() as connection:
        connection.execute("ALTER TABLE local_models DROP COLUMN partial_update")
    database.initialize()
    # An existing copy without a SHA is not necessarily partially updated.
    assert database.get_local_model("acme/tiny")["partial_update"] is False
    database.upsert_local_model({**record, "partial_update": True})
    database.initialize()
    assert database.get_local_model("acme/tiny")["partial_update"] is True


def test_remote_only_partial_copy_stays_unpinned_after_s3_discovery(tmp_path):
    from app.config import Settings
    from app.indexer import LocalModelIndexer
    from app.storage import S3ModelStorage
    from test_core import FakeS3Client

    settings = Settings(
        model_storage=(tmp_path / "models").resolve(), data_dir=(tmp_path / "data").resolve(),
        model_storage_backend="s3", s3_bucket="models", s3_prefix="library",
    )
    settings.ensure_directories()
    database = Database(settings.database_path)
    database.initialize()
    storage = S3ModelStorage(settings, client=FakeS3Client(), transfer_config=object())
    root = settings.model_storage / "huggingface/acme/tiny"
    root.mkdir(parents=True)
    write_manifest(root, _manifest(sha=None, revision=None, partial_update=True))
    (root / "model.safetensors").write_bytes(b"weights")
    storage.sync_repository("acme/tiny", root)
    storage.evict_repository_cache("acme/tiny")
    remote, = storage.discover_repositories()
    copy = LocalModelIndexer(settings, database).index_remote(remote)
    assert copy["cached"] is False
    assert copy["sha"] is None
    assert copy["partial_update"] is True
