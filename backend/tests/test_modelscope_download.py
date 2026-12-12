"""The ModelScope queue path, exercised end to end without the network.

The adapter's HTTP surface is covered in test_modelscope.py; here the
fake hub answers the planner questions and the transfer worker is
stubbed to write files, so what pins down is everything around the
transfer: source routing, the frozen plan, the subprocess argv/env,
the nested manifest, and the database row.
"""

from __future__ import annotations

import json
import time as time_module
from pathlib import Path

import pytest

from app.config import Settings
from app.database import Database
from app.downloads import DownloadManager
from app.indexer import LocalModelIndexer
from app.manifests import read_manifest
from app.sources import build_sources
from app.storage import FilesystemModelStorage


@pytest.fixture()
def ms_manager(tmp_path: Path):
    settings = Settings(
        model_storage=(tmp_path / "models").resolve(),
        data_dir=(tmp_path / "data").resolve(),
        enable_modelscope=True,
    )
    settings.ensure_directories()
    database = Database(settings.database_path)
    database.initialize()
    sources = build_sources(settings)

    class Hub:
        settings_obj = settings

        @staticmethod
        def model_details(repo_id: str, revision: str, **kwargs):
            assert kwargs.get("source") == "modelscope"
            return {
                "id": repo_id,
                "sha": "deadbeef" * 5,
                "revision": revision or "master",
                "source_url": f"https://modelscope.cn/{repo_id}",
                "pipeline_tag": "text-generation",
                "library_name": "transformers",
                "license": "apache-2.0",
                "gated": False,
                "files": [
                    {"path": "model.safetensors", "size": 5, "blob_id": "b" * 64},
                    {"path": "config.json", "size": 20, "blob_id": "c" * 64},
                ],
                "total_bytes": 25,
                "security_status": None,
            }

    class FakeMSAdapter:
        provider = "modelscope"

        def list_files_for_plan(self, repo_id, revision, selection):
            return [
                {"path": "model.safetensors", "size": 5, "blob_id": "b" * 64},
                {"path": "config.json", "size": 20, "blob_id": "c" * 64},
            ]

    hub = Hub()
    hub.adapter_for = lambda source=None: FakeMSAdapter()  # type: ignore[attr-defined]
    manager = DownloadManager(
        settings,
        database,
        hub,
        LocalModelIndexer(settings, database),
        FilesystemModelStorage(settings),
        sources=sources,
    )
    manager._retry_delay = lambda attempt: 0  # type: ignore[method-assign]

    def await_terminal(download_id: str, timeout: float = 2.0):
        deadline = time_module.monotonic() + timeout
        while time_module.monotonic() < deadline:
            row = database.get_download(download_id)
            if row and row["status"] in {"complete", "failed", "cancelled"}:
                return row
            time_module.sleep(0.01)
        raise AssertionError("download did not reach a terminal status")

    return manager, database, await_terminal, settings


def test_ms_download_flows_plan_to_nested_manifest(ms_manager):
    manager, database, await_terminal, settings = ms_manager

    def write_snapshot(download_id, download, target, cancel_event):
        (target / "model.safetensors").write_bytes(b"tiny5")
        (target / "config.json").write_bytes(b"{}")

    manager._download_snapshot = write_snapshot  # type: ignore[method-assign]

    job = manager.queue("acme/tiny", "", "full", source="modelscope")
    assert job["source"] == "modelscope"
    assert job["revision"] == "master"

    finished = await_terminal(job["id"])
    assert finished["status"] == "complete"

    manifest_path = settings.model_storage / "modelscope" / "acme" / "tiny" / ".modelmanifest.json"
    manifest = read_manifest(manifest_path.parent)
    assert manifest["source"] == "modelscope"
    assert manifest["revision"] == "master"
    assert manifest["sha"] == "deadbeef" * 5

    row = database.get_local_model("acme/tiny", source="modelscope")
    assert row is not None
    assert row["revision"] == "master"
    assert row["sha"] == "deadbeef" * 5


def test_ms_worker_argv_and_environment(ms_manager):
    manager, database, await_terminal, settings = ms_manager

    job = manager.queue("acme/tiny", "", "full", source="modelscope")
    record = database.get_download(job["id"])
    target = settings.model_storage / "modelscope" / "acme" / "tiny"
    command = manager._worker_command(record, target)
    source_index = command.index("--source")
    assert command[source_index + 1] == "modelscope"
    # no pinned endpoint: the worker lets the SDK probe its defaults
    assert "--endpoint" not in command

    env = manager._worker_environment(job["id"])
    assert "HF_TOKEN" not in env
    assert "HF_HUB_DISABLE_XET" in env

    manager.shutdown()


def test_pinned_endpoint_flows_to_worker_argv(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("MODELSCOPE_API_TOKEN", "ms-unit-token")
    settings = Settings(
        model_storage=(tmp_path / "models").resolve(),
        data_dir=(tmp_path / "data").resolve(),
        enable_modelscope=True,
        modelscope_endpoint="https://modelscope.ai",
    )
    settings.ensure_directories()
    database = Database(settings.database_path)
    database.initialize()
    sources = build_sources(settings)

    class Hub:
        @staticmethod
        def model_details(repo_id: str, revision: str, **kwargs):
            raise AssertionError("not reached in this test")

    hub = Hub()
    manager = DownloadManager(
        settings,
        database,
        hub,
        LocalModelIndexer(settings, database),
        FilesystemModelStorage(settings),
        sources=sources,
    )
    record = {
        "id": "job-1",
        "source": "modelscope",
        "repo_id": "acme/tiny",
        "revision": "master",
        "payload": {"plan": {"resolved_sha": "deadbeef" * 5}, "allow_patterns": [], "ignore_patterns": []},
    }
    target = settings.model_storage / "modelscope" / "acme" / "tiny"
    command = manager._worker_command(record, target)
    endpoint_index = command.index("--endpoint")
    assert command[endpoint_index + 1] == "https://modelscope.ai"
    env = manager._worker_environment(record)
    assert env.get("MODELSCOPE_API_TOKEN") == "ms-unit-token"
    assert env.get("MODELSCOPE_ENDPOINT") == "https://modelscope.ai"
