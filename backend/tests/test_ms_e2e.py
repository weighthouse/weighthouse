"""End-to-end: the real modelscope-hub client pulls from this instance."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import socket
import threading
import time

import pytest
import uvicorn

import app.main as main_module
from app.agentkeys import generate_agent_key, key_hint
from app.manifests import write_manifest
import json
import uuid

pytest.importorskip("modelscope_hub")
from modelscope_hub.compat import snapshot_download  # noqa: E402


def _seed_filesystem_copy() -> str:
    storage = Path(main_module.settings.model_storage)
    repo_id = "acme/e2e-model"
    root = storage / "huggingface" / repo_id
    root.mkdir(parents=True, exist_ok=True)
    (root / "model.safetensors").write_bytes(b"W" * 1000)
    (root / "config.json").write_text('{"architectures": ["E2E"]}\n')
    write_manifest(
        root,
        {
            "status": "complete",
            "schema_version": 2,
            "repo_id": repo_id,
            "revision": "main",
            "sha": "sha-e2e",
            "total_bytes": 1021,
            "file_count": 2,
        },
    )
    moment = datetime.now(timezone.utc).isoformat(timespec="seconds")
    main_module.database.upsert_local_model(
        {
            "repo_id": repo_id,
            "relative_path": f"huggingface/{repo_id}",
            "size_bytes": 1021,
            "file_count": 2,
            "modified_at": moment,
            "downloaded_at": moment,
            "revision": "main",
            "sha": "sha-e2e",
            "pipeline_tag": "text-generation",
            "library_name": "transformers",
            "license": "apache-2.0",
            "tags_json": '["e2e"]',
            "config_json": "{}",
            "source_url": None,
            "managed": 1,
            "storage_backend": "filesystem",
            "cached": 1,
            "remote_uri": None,
            "location": "primary",
            "source": "huggingface",
        }
    )
    return repo_id


def _mint_consumer_key() -> str:
    raw, digest = generate_agent_key()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    owner = main_module.database.list_users()[0]
    main_module.database.create_agent_key(
        {
            "id": uuid.uuid4().hex,
            "name": "ms-e2e",
            "key_hash": digest,
            "key_hint": key_hint(raw),
            "scopes_json": json.dumps(["hub:read", "hub:pull"]),
            "user_id": owner["id"],
            "created_at": now,
            "last_used_at": None,
            "revoked_at": None,
        }
    )
    return raw


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_hf_hub_download(tmp_path: Path):
    from huggingface_hub import hf_hub_download

    _seed_filesystem_copy()
    raw_key = _mint_consumer_key()
    saved = {}
    for attr, value in (("hub_enabled", True), ("hub_providers", "hf")):
        saved[attr] = getattr(main_module.settings, attr)
        object.__setattr__(main_module.settings, attr, value)

    port = _free_port()
    config = uvicorn.Config(main_module.app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.time() + 10
        while time.time() < deadline and not server.started:
            time.sleep(0.05)
        assert server.started

        path = hf_hub_download(
            "acme/e2e-model",
            "config.json",
            endpoint=f"http://127.0.0.1:{port}",
            token=raw_key,
            local_dir=str(tmp_path / "out"),
        )

        import json as _json

        assert _json.loads(Path(path).read_text())["architectures"] == ["E2E"]
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        for attr, value in saved.items():
            object.__setattr__(main_module.settings, attr, value)


def test_modelscope_hub_snapshot_download(tmp_path: Path):
    _seed_filesystem_copy()
    raw_key = _mint_consumer_key()
    previous = {}
    for attr, value in (("hub_enabled", True), ("hub_providers", "modelscope")):
        previous[attr] = getattr(main_module.settings, attr)
        object.__setattr__(main_module.settings, attr, value)

    port = _free_port()
    config = uvicorn.Config(
        main_module.app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.time() + 10
        while time.time() < deadline and not server.started:
            time.sleep(0.05)
        assert server.started

        snapshot_download(
            "acme/e2e-model",
            endpoint=f"http://127.0.0.1:{port}",
            token=raw_key,
            cache_dir=str(tmp_path / "cache"),
            local_dir=str(tmp_path / "out"),
            max_workers=1,
        )

        assert (tmp_path / "out" / "model.safetensors").read_bytes() == b"W" * 1000
        assert json.loads((tmp_path / "out" / "config.json").read_text())["architectures"] == ["E2E"]

    finally:
        server.should_exit = True
        thread.join(timeout=5)
        for attr, value in previous.items():
            object.__setattr__(main_module.settings, attr, value)
