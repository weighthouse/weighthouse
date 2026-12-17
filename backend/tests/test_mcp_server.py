"""MCP server: the JSON-RPC framing and the scope-gated tool surface.

These tests exercise ``handle_mcp_message`` in isolation with a small
services bundle over a real Database — the framing rules (single
message, parse-vs-protocol errors, notifications without responses)
and the authorization ladder (per-tool scopes, destructive refusals)
stay pinned independently of any MCP client.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.database import Database
from app.mcp_server import (
    MCP_PROTOCOL_VERSION,
    McpServices,
    call_tool,
    handle_mcp_message,
    tool_definitions,
)


@pytest.fixture()
def database(tmp_path: Path) -> Database:
    database = Database(tmp_path / "library.sqlite3")
    database.initialize()
    database.create_user(
        {
            "id": "owner-1",
            "username": "keeper",
            "display_name": "The Keeper",
            "password_hash": "x",
            "role": "admin",
            "created_at": "2026-09-26T00:00:00+00:00",
            "updated_at": "2026-09-26T00:00:00+00:00",
        }
    )
    database.upsert_local_model(
        {
            "repo_id": "acme/echo",
            "relative_path": "acme/echo",
            "size_bytes": 42,
            "file_count": 2,
            "modified_at": "2026-09-26T01:00:00+00:00",
            "downloaded_at": None,
            "revision": "main",
            "sha": "sha-x",
            "pipeline_tag": "text-generation",
            "library_name": "transformers",
            "license": "mit",
            "tags_json": "[]",
            "config_json": "{}",
            "source_url": "https://huggingface.co/acme/echo",
            "managed": True,
            "storage_backend": "filesystem",
            "cached": True,
            "remote_uri": None,
        }
    )
    return database


def _services(database: Database) -> McpServices:
    stub = SimpleNamespace()
    stub.search_models = lambda *args, **kwargs: []
    stub.model_details = lambda *args, **kwargs: {}
    stub._plan = lambda *args, **kwargs: (None, {})
    stub.queue = lambda *a, **kw: {}
    stub.files_for_model = lambda repo_id, **kwargs: {"model": repo_id, "files": []}
    stub.list_repository_files = lambda repo_id, *, source: {"model": repo_id, "files": []}
    stub.sync_repository = lambda *args, **kwargs: None
    stub.health = lambda: {}
    location = SimpleNamespace(name="primary", root=Path("/models"))
    return McpServices(
        database=database,
        hub=stub,
        downloads=stub,
        indexer=stub,
        model_storage=stub,
        settings=SimpleNamespace(model_storage=Path("/models")),
        tracked_update_diff=lambda model, root: {"upstream": {"sha": "abc"}, "files": []},
        locations=[location],
    )


ALL_SCOPES = {"search", "read", "queue", "mutate"}


def test_initialize_handshake_versions_the_server(database: Database):
    status, response = handle_mcp_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "t"}},
        },
        {"id": "owner-1"},
        ALL_SCOPES,
        _services(database),
    )
    assert status == 200
    result = response["result"]
    assert result["protocolVersion"] == MCP_PROTOCOL_VERSION
    assert "tools" in result["capabilities"]
    assert result["serverInfo"]["name"]


def test_tools_list_hides_internals_and_matches_handlers(database: Database):
    status, response = handle_mcp_message(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"id": "owner-1"},
        ALL_SCOPES,
        _services(database),
    )
    tools = response["result"]["tools"]
    names = [tool["name"] for tool in tools]
    assert "search_models" in names and "delete_copy" in names
    assert all("requiredScope" not in tool and "requiredPermission" not in tool for tool in tools)
    assert all(tool["inputSchema"]["type"] == "object" for tool in tools)


def test_notifications_answer_202_and_batches_reject(database: Database):
    services = _services(database)
    user = {"id": "owner-1"}
    status, response = handle_mcp_message(
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        user,
        ALL_SCOPES,
        services,
    )
    assert (status, response) == (202, None)
    status, response = handle_mcp_message(
        [{"jsonrpc": "2.0", "id": 1, "method": "ping"}],
        user,
        ALL_SCOPES,
        services,
    )
    assert status == 400
    assert response["error"]["code"] == -32600
    status, response = handle_mcp_message(
        {"jsonrpc": "1.0", "id": 1, "method": "ping"},
        user,
        ALL_SCOPES,
        services,
    )
    assert response["error"]["code"] == -32600


def test_unknown_methods_and_tools_frame_errors(database: Database):
    services = _services(database)
    user = {"id": "owner-1"}
    status, response = handle_mcp_message(
        {"jsonrpc": "2.0", "id": 3, "method": "prompts/list"},
        user,
        ALL_SCOPES,
        services,
    )
    assert status == 400
    assert response["error"]["code"] == -32601

    status, response = handle_mcp_message(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "nope"}},
        user,
        ALL_SCOPES,
        services,
    )
    assert status == 400
    assert response["error"]["code"] == -32602

    status, response = handle_mcp_message(
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "library_list"}},
        user,
        ALL_SCOPES,
        services,
    )
    assert status == 200
    result = response["result"]
    assert result["structuredContent"]["count"] == 1
    assert result["structuredContent"]["items"][0]["repo_id"] == "acme/echo"
    assert result["content"][0]["type"] == "text"


def test_scope_denial_is_an_honest_tool_result(database: Database):
    result = call_tool(
        "library_list", {}, {"id": "owner-1"}, {"search"}, _services(database)
    )
    assert result["isError"] is True
    assert "'read'" in result["content"][0]["text"]


def test_delete_copy_refuses_without_explicit_confirmation(database: Database):
    result = call_tool(
        "delete_copy",
        {"repo_id": "acme/echo"},
        {"id": "owner-1"},
        ALL_SCOPES,
        _services(database),
    )
    assert result["isError"] is True
    assert "confirmation=repo_id" in result["content"][0]["text"]


def test_delete_copy_refuses_a_wrong_confirmation_string(database: Database):
    result = call_tool(
        "delete_copy",
        {"repo_id": "acme/echo", "confirmation": "acme/other"},
        {"id": "owner-1"},
        ALL_SCOPES,
        _services(database),
    )
    assert result["isError"] is True
    assert "confirmation=repo_id" in result["content"][0]["text"]


def test_storage_locations_reports_the_primary(database: Database):
    result = call_tool(
        "storage_locations", {}, {"id": "owner-1"}, {"read"}, _services(database)
    )
    payload = result["structuredContent"]
    assert payload["primary"] == "primary"
    assert payload["count"] == 1


def test_model_files_reads_the_visible_copy(database: Database):
    result = call_tool(
        "model_files",
        {"repo_id": "acme/echo"},
        {"id": "owner-1"},
        {"read"},
        _services(database),
    )
    assert result["structuredContent"]["model"] == "acme/echo"


def test_unknown_repo_is_a_tool_error_not_a_crash(database: Database):
    result = call_tool(
        "model_files",
        {"repo_id": "acme/ghost"},
        {"id": "owner-1"},
        {"read"},
        _services(database),
    )
    assert result["isError"] is True
    assert "not found" in result["content"][0]["text"]


def test_every_tool_has_a_matching_key_scope_and_session_permission():
    from app.mcp_server import TOOL_HANDLERS
    from app.rbac import SCOPE_TO_ATOM

    tools = tool_definitions()
    assert {t["name"] for t in tools} == set(TOOL_HANDLERS)
    for tool in tools:
        assert tool["requiredPermission"] in SCOPE_TO_ATOM[tool["requiredScope"]]


def _second_copy(database, **overrides):
    with database.connect() as connection:
        record = dict(connection.execute("SELECT * FROM local_models WHERE source = 'huggingface'").fetchone())
    database.upsert_local_model({
        **record, "source": "modelscope", "relative_path": "modelscope/acme/echo", **overrides,
    })


def test_tool_schemas_distinguish_enabled_sources_from_stored_copies(database):
    from app.sources import build_sources

    services = _services(database)
    services.hub.sources = build_sources(SimpleNamespace(disable_huggingface=True, enable_modelscope=True))
    _, result = handle_mcp_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, {"id": "owner-1"}, ALL_SCOPES, services
    )
    schemas = {t["name"]: t["inputSchema"]["properties"] for t in result["result"]["tools"]}
    for tool in ("search_models", "model_details", "plan_download", "queue_download"):
        assert schemas[tool]["source"]["enum"] == ["modelscope"]
        assert schemas[tool]["source"]["default"] == "modelscope"
    for tool in ("library_list", "model_files", "verify_copy", "check_updates", "queue_update",
                 "delete_files", "delete_copy", "move_copy"):
        assert schemas[tool]["source"]["type"] == "string"
        assert "enum" not in schemas[tool]["source"]


@pytest.mark.parametrize("name", [
    "model_files", "check_updates", "verify_copy", "queue_update", "move_copy", "delete_files", "delete_copy"
])
def test_copy_tools_fail_closed_without_an_unambiguous_match(database, name):
    _second_copy(database)
    services = _services(database)
    args = {"repo_id": "acme/echo", "confirmation": "acme/echo", "paths": ["a.bin"], "destination": "hot"}
    result = call_tool(name, args, {"id": "owner-1"}, ALL_SCOPES, services)
    assert result["isError"] and "more than one source" in result["content"][0]["text"]
    for invalid in ("wrong", "", "../models", 4, None):
        result = call_tool(name, {**args, "source": invalid}, {"id": "owner-1"}, ALL_SCOPES, services)
        assert result["isError"]
    assert len(database.find_local_models("acme/echo")) == 2


def test_stored_source_works_offline_and_reaches_uncached_files(database):
    from app.sources import SourceRegistry

    _second_copy(database, cached=False, storage_backend="s3")
    services = _services(database)
    services.hub.sources = SourceRegistry([], None)
    services.model_storage.list_repository_files = lambda repo_id, *, source: {"files": [source]}
    user = {"id": "owner-1"}
    args = {"source": "modelscope", "repo_id": "acme/echo"}
    listing = call_tool("library_list", {"source": "modelscope"}, user, ALL_SCOPES, services)
    assert [m["source"] for m in listing["structuredContent"]["items"]] == ["modelscope"]
    files = call_tool("model_files", args, user, ALL_SCOPES, services)
    assert files["structuredContent"] == {"files": ["modelscope"], "source": "modelscope"}
    assert call_tool("queue_download", args, user, ALL_SCOPES, services)["isError"]


def test_queue_update_uses_selected_source_and_exact_upstream_revision(database):
    _second_copy(database)
    services = _services(database)

    def diff(model, root):
        assert model["source"] == "modelscope" and root == Path("/models/modelscope/acme/echo")
        return {"upstream": {"sha": "ms-sha"}, "files": [{"path": "config.json", "status": "changed"}]}

    services.tracked_update_diff = diff
    services.downloads.queue = lambda repo_id, revision, **kwargs: {"revision": revision, **kwargs}
    result = call_tool("queue_update", {"repo_id": "acme/echo", "source": "modelscope"},
                       {"id": "owner-1"}, ALL_SCOPES, services)
    job = result["structuredContent"]["job"]
    assert job["source"] == "modelscope" and job["revision"] == "ms-sha"
    assert job["update_merge"] and job["custom_include"] == ["config.json"]


def test_delete_copy_preserves_sibling_and_passes_source_to_storage(database, tmp_path):
    _second_copy(database)
    services = _services(database)
    services.locations[0].root = services.settings.model_storage = tmp_path
    roots = [tmp_path / p / "acme/echo" for p in ("modelscope", "huggingface")]
    for root in roots:
        root.mkdir(parents=True)
    deleted = []
    services.model_storage.delete_repository = lambda repo_id, *, source: deleted.append((repo_id, source))
    result = call_tool("delete_copy", {
        "repo_id": "acme/echo", "confirmation": "acme/echo", "source": "modelscope",
    }, {"id": "owner-1"}, ALL_SCOPES, services)
    assert result["structuredContent"]["source"] == "modelscope"
    assert not roots[0].exists() and roots[1].exists()
    assert deleted == [("acme/echo", "modelscope")]
    assert [m["source"] for m in database.find_local_models("acme/echo")] == ["huggingface"]


def test_modelscope_primary_planning_download_and_watch_agree(database, tmp_path):
    from app.sources import build_sources

    services = _services(database)
    services.settings.model_storage = tmp_path
    services.hub.sources = build_sources(SimpleNamespace(disable_huggingface=True, enable_modelscope=True))
    services.downloads.hub = services.hub
    services.hub.model_details = lambda repo, rev, *, source: {"revision": rev, "source": source}
    services.downloads._plan = lambda repo, rev, selection, root, details, source: (
        SimpleNamespace(to_payload=lambda: {"revision": rev, "path": str(root), "source": source}), {}
    )
    services.downloads.queue = lambda repo, rev, mode, **kw: {"revision": rev, "source": kw["source"]}
    watched = []
    services.watch_ensure = lambda repo, owner, *, source: watched.append(source)
    args = {"repo_id": "acme/echo"}
    user = {"id": "owner-1"}
    detail = call_tool("model_details", args, user, ALL_SCOPES, services)["structuredContent"]
    assert detail == {"revision": "master", "source": "modelscope", "local": False}
    plan = call_tool("plan_download", args, user, ALL_SCOPES, services)["structuredContent"]["plan"]
    assert plan == {"revision": "master", "source": "modelscope", "path": str(tmp_path.resolve() / "modelscope/acme/echo")}
    queued = call_tool("queue_download", args, user, ALL_SCOPES, services)["structuredContent"]["job"]
    assert queued == {"revision": "master", "source": "modelscope"}
    assert watched == ["modelscope"]
