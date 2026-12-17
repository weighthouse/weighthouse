"""Uploaded repositories have no upstream: /updates fails honestly, never
reaches the hub, and the UI surface stays hidden. The route test pins
that the 409 is deliberate, not an artifact of a missing source."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest


@pytest.fixture()
def booted_app(client):
    import app.main as main_module

    sign_in = client.post(
        "/api/auth/setup",
        json={"username": "keeper", "display_name": "Keeper", "password": "longenough1"},
    ).json()["csrf_token"]
    return {"module": main_module, "csrf": sign_in}


def test_uploaded_copy_refuses_update_check_and_apply(client, booted_app):
    import app.main as main_module
    from app.manifests import write_manifest

    repo_id = "keeper/uploaded"
    root = Path(main_module.settings.model_storage) / repo_id
    root.mkdir(parents=True, exist_ok=True)
    (root / "model.safetensors").write_bytes(b"w" * 100)
    write_manifest(
        root,
        {
            "status": "complete",
            "schema_version": 2,
            "repo_id": repo_id,
            "revision": "main",
            "sha": "sha-x",
            "total_bytes": 100,
            "file_count": 1,
        },
    )
    for stale_source in ("huggingface", "user-upload"):
        main_module.database.delete_local_model(repo_id, source=stale_source)
    moment = datetime.now(timezone.utc).isoformat(timespec="seconds")
    main_module.database.upsert_local_model(
        {
            "repo_id": repo_id,
            "relative_path": repo_id,
            "size_bytes": 100,
            "file_count": 1,
            "modified_at": moment,
            "downloaded_at": moment,
            "revision": "main",
            "sha": "sha-x",
            "pipeline_tag": None,
            "library_name": None,
            "license": None,
            "tags_json": "[]",
            "config_json": "{}",
            "source_url": None,
            "managed": 1,
            "storage_backend": "filesystem",
            "cached": 1,
            "remote_uri": None,
            "location": "primary",
            "source": "user-upload",
        }
    )

    check = client.get(f"/api/local-models/{repo_id}/updates")
    assert check.status_code == 409
    assert "no upstream" in check.json()["detail"]

    headers = {"X-CSRF-Token": booted_app["csrf"]}
    applied = client.post(
        f"/api/local-models/{repo_id}/updates/apply",
        json={"paths": ["model.safetensors"]},
        headers=headers,
    )
    assert applied.status_code == 409
    assert "no upstream" in applied.json()["detail"]
