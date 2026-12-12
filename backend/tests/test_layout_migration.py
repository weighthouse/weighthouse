"""The layout migration tool: flat storage → per-source nesting.

These tests run the real tool against a real (temporary) library:
no mocks — the moves, the journal, and the database updates are what
the operator will run against their own terabytes.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.config import Settings
from app.database import Database
from app.layout_migration import JOURNAL_NAME, run
from app.manifests import read_manifest, write_manifest


def _settings(tmp_path: Path) -> Settings:
    storage = (tmp_path / "models").resolve()
    data = (tmp_path / "data").resolve()
    settings = Settings(model_storage=storage, data_dir=data)
    settings.ensure_directories()
    return settings


def _seed(settings: Settings, *, with_upload: bool = True) -> dict[str, Path]:
    storage = settings.model_storage
    database = Database(settings.database_target)
    database.initialize()
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO users VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("owner-1", "owner", "Owner", "hash", "admin", "2026-01-01", "2026-01-01"),
        )

    flat_hf = storage / "acme" / "rocket"
    flat_hf.mkdir(parents=True)
    (flat_hf / "config.json").write_text(json.dumps({"model_type": "rocket"}), encoding="utf-8")
    (flat_hf / "model.safetensors").write_bytes(b"weights-hf")
    write_manifest(
        flat_hf,
        {
            "status": "complete",
            "repo_id": "acme/rocket",
            "source": "huggingface",
            "revision": "main",
            "sha": "hf-sha",
            "downloaded_at": "2026-01-01",
            "total_bytes": 11,
            "file_count": 2,
        },
    )
    database.upsert_local_model({
        "source": "huggingface",
        "repo_id": "acme/rocket",
        "relative_path": "acme/rocket",
        "size_bytes": 11,
        "file_count": 2,
        "modified_at": "2026-01-01",
        "downloaded_at": "2026-01-01",
        "revision": "main",
        "sha": "hf-sha",
        "pipeline_tag": None,
        "library_name": None,
        "license": None,
        "tags_json": "[]",
        "config_json": "{}",
        "source_url": "https://huggingface.co/acme/rocket",
        "managed": 1,
        "storage_backend": "filesystem",
        "cached": 1,
        "remote_uri": None,
        "location": "primary",
        "parameter_count": None,
    })

    upload_dir = None
    if with_upload:
        upload_dir = storage / "me" / "notes"
        upload_dir.mkdir(parents=True)
        (upload_dir / "notes.bin").write_bytes(b"notes-upload")
        write_manifest(
            upload_dir,
            {
                "status": "complete",
                "repo_id": "me/notes",
                "source": "user-upload",
                "owner_id": "owner-1",
                "uploaded_at": "2026-01-01",
                "total_bytes": 13,
                "file_count": 1,
            },
        )
        database.create_owned_repository({
            "id": "own-1",
            "owner_id": "owner-1",
            "repo_id": "me/notes",
            "description": "",
            "visibility": "private",
            "status": "ready",
            "created_at": "2026-01-01",
            "updated_at": "2026-01-01",
        })
        database.upsert_local_model({
            "source": "user-upload",
            "repo_id": "me/notes",
            "relative_path": "me/notes",
            "size_bytes": 13,
            "file_count": 1,
            "modified_at": "2026-01-01",
            "downloaded_at": None,
            "revision": None,
            "sha": None,
            "pipeline_tag": None,
            "library_name": None,
            "license": None,
            "tags_json": "[]",
            "config_json": "{}",
            "source_url": None,
            "managed": 0,
            "storage_backend": "filesystem",
            "cached": 1,
            "remote_uri": None,
            "location": "primary",
            "parameter_count": None,
        })

    return {"hf": flat_hf, "upload": upload_dir}


def _run(tmp_path: Path, *argv: str, settings: Settings | None = None) -> int:
    return run(list(argv), settings=settings)


def test_dry_run_reports_plan_and_moves_nothing(tmp_path: Path, capsys):
    settings = _settings(tmp_path)
    paths = _seed(settings)
    assert _run(tmp_path, "--dry-run", settings=settings) == 0
    output = capsys.readouterr().out
    assert "acme/rocket" in output
    assert "Dry run" in output
    assert (paths["hf"] / "model.safetensors").read_bytes() == b"weights-hf"
    assert not (settings.model_storage / "huggingface" / "acme" / "rocket").exists()
    database = Database(settings.database_target)
    row = database.get_local_model("acme/rocket")
    assert row["relative_path"] == "acme/rocket"


def test_apply_nests_copies_and_updates_rows(tmp_path: Path, capsys):
    settings = _settings(tmp_path)
    paths = _seed(settings)
    before = read_manifest(paths["hf"])
    assert _run(tmp_path, "--apply", settings=settings) == 0
    nested_hf = settings.model_storage / "huggingface" / "acme" / "rocket"
    assert (nested_hf / "model.safetensors").read_bytes() == b"weights-hf"
    assert read_manifest(nested_hf) == before
    assert not paths["hf"].exists()
    nested_upload = settings.model_storage / "user-upload" / "me" / "notes"
    assert (nested_upload / "notes.bin").read_bytes() == b"notes-upload"

    database = Database(settings.database_target)
    assert database.get_local_model("acme/rocket")["relative_path"] == "huggingface/acme/rocket"
    assert database.get_local_model("me/notes", source="user-upload")["relative_path"] == "user-upload/me/notes"

    journal = settings.data_dir / JOURNAL_NAME
    phases = [json.loads(line)["phase"] for line in journal.read_text().splitlines()]
    assert "planned" in phases and "moved" in phases and "done" in phases


def test_apply_is_idempotent(tmp_path: Path, capsys):
    settings = _settings(tmp_path)
    _seed(settings)
    assert _run(tmp_path, "--apply", settings=settings) == 0
    assert _run(tmp_path, "--apply", settings=settings) == 0
    output = capsys.readouterr().out
    assert "Nothing to migrate" in output


def test_existing_target_refuses_the_whole_run(tmp_path: Path, capsys):
    settings = _settings(tmp_path)
    paths = _seed(settings)
    collision = settings.model_storage / "huggingface" / "acme" / "rocket"
    collision.mkdir(parents=True)
    assert _run(tmp_path, "--apply", settings=settings) == 2
    output = capsys.readouterr().out
    assert "Refusing to start" in output
    assert (paths["hf"] / "model.safetensors").read_bytes() == b"weights-hf"


def test_unfinished_download_refuses_the_run(tmp_path: Path, capsys):
    settings = _settings(tmp_path)
    _seed(settings)
    database = Database(settings.database_target)
    created = "2026-01-01T00:00:00+00:00"
    database.create_download({
        "id": "paused-job",
        "repo_id": "acme/rocket",
        "revision": "main",
        "status": "paused",
        "total_bytes": 0,
        "downloaded_bytes": 0,
        "progress": 0,
        "speed_bps": 0,
        "error": None,
        "target_path": None,
        "payload_json": "{}",
        "metadata_json": "{}",
        "created_at": created,
        "updated_at": created,
        "completed_at": None,
        "user_id": None,
        "queued_at": None,
    })
    assert _run(tmp_path, "--apply", settings=settings) == 2
    output = capsys.readouterr().out
    assert "unfinished" in output


def test_missing_directory_is_reported_but_not_fatal(tmp_path: Path, capsys):
    settings = _settings(tmp_path)
    paths = _seed(settings)
    import shutil

    shutil.rmtree(paths["hf"])
    assert _run(tmp_path, "--apply", settings=settings) == 0
    output = capsys.readouterr().out
    assert "missing from disk" in output
