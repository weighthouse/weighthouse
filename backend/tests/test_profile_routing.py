"""Exercise named profiles through SDK selection without contacting either hub."""

import json
import sys
from unittest.mock import Mock

import httpx
import pytest

from app import download_worker
from app.config import Settings
from app.downloads import DownloadManager
from app.hub_service import HubService
from app.planning import resolve_selection
from app.sources import build_sources


@pytest.fixture
def mirrors(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "global-test-value")
    monkeypatch.setenv("MODELSCOPE_TOKEN", "global-ms-test-value")
    monkeypatch.setenv("MS_MIRROR_TOKEN", "ms-test-value")
    settings = Settings(
        data_dir=tmp_path, hf_token="global-test-value", hf_endpoint="https://default.example",
        sources_json=json.dumps([
            {"id": "hf-lab", "provider": "huggingface", "endpoint": "https://hf.example",
             "token_env": "HF_MIRROR_TOKEN"},
            {"id": "ms-lab", "provider": "modelscope", "endpoint": "https://ms.example",
             "token_env": "MS_MIRROR_TOKEN"},
        ]),
    )
    sources = build_sources(settings)
    hub = HubService(settings, sources)
    manager = DownloadManager(settings, Mock(), hub, Mock(), sources=sources)
    try:
        yield manager
    finally:
        manager.shutdown()
        hub.close()


@pytest.fixture(params=["hf-test-value", None])
def mirror_token(request, monkeypatch):
    if request.param:
        monkeypatch.setenv("HF_MIRROR_TOKEN", request.param)
    else:
        monkeypatch.delenv("HF_MIRROR_TOKEN", raising=False)
    return request.param


def test_hf_profile_is_consistent(mirror_token, mirrors, tmp_path, monkeypatch):
    repo = "acme/tiny"
    job = {"id": "job", "source": "hf-lab", "repo_id": repo, "revision": "abc"}
    adapter = mirrors.hub.adapter_for("hf-lab")
    assert adapter.api.endpoint == "https://hf.example"
    assert adapter.api.token == (mirror_token or False)

    card = tmp_path / "README.md"
    card.write_text("sample card")
    download = Mock(return_value=card)
    monkeypatch.setattr("app.providers.huggingface.hf_hub_download", download)
    assert adapter.read_model_card(repo, "abc")
    plan = Mock(return_value=[])
    monkeypatch.setattr("app.downloads.snapshot_download", plan)
    mirrors._dry_run(repo, "abc", resolve_selection("full"), tmp_path, "hf-lab")
    for call in (download, plan):
        assert call.call_args.kwargs["endpoint"] == "https://hf.example"
        assert call.call_args.kwargs["token"] == (mirror_token or False)

    def range_reply(request):
        assert request.url.host == "hf.example"
        assert request.headers.get("Authorization") == (f"Bearer {mirror_token}" if mirror_token else None)
        return httpx.Response(206, content=b"GGUF", headers={"Content-Range": "bytes 0-3/100"})

    adapter.range_client.close()
    adapter.range_client = httpx.Client(transport=httpx.MockTransport(range_reply))
    adapter.read_gguf_range(repo, "model.gguf", "abc", "bytes=0-3")
    cmd = mirrors._worker_command(job, tmp_path)
    assert cmd[cmd.index("--endpoint") + 1] == "https://hf.example"
    env = mirrors._worker_environment(job)
    assert env["HF_ENDPOINT"] == "https://hf.example"
    assert env.get("HF_TOKEN") == mirror_token
    assert "MS_MIRROR_TOKEN" not in env and "MODELSCOPE_TOKEN" not in env


def test_named_modelscope_profile_uses_modelscope_worker(mirrors, tmp_path, monkeypatch):
    job = {"id": "job", "source": "ms-lab", "repo_id": "acme/tiny", "revision": "abc"}
    cmd = mirrors._worker_command(job, tmp_path)
    env = mirrors._worker_environment(job)
    assert "HF_TOKEN" not in env
    assert env["MODELSCOPE_API_TOKEN"] == "ms-test-value"
    monkeypatch.setenv("MODELSCOPE_API_TOKEN", env["MODELSCOPE_API_TOKEN"])
    monkeypatch.setattr(sys, "argv", cmd[2:])
    transfer = Mock()
    from importlib import import_module
    sdk = import_module("modelscope_hub.compat.snapshot_download")
    monkeypatch.setattr(sdk, "snapshot_download", transfer)
    monkeypatch.setattr(download_worker, "hf_snapshot_download", Mock(side_effect=AssertionError))
    download_worker.main()
    assert transfer.call_args.kwargs["endpoint"] == "https://ms.example"
    assert transfer.call_args.kwargs["token"] == "ms-test-value"
    assert job["source"] == "ms-lab"
