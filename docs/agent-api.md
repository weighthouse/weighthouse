# Agents and MCP

Give your inventory job and your download assistant different keys. Their request histories will tell you which one asked Weighthouse to queue a download. You can also retire one without changing the other.

## Give a research agent its own identity

For a [model shortlist](../SKILLS.md#what-should-i-try-this-weekend), create a key named `weekend-research` with `search` and `read`. A second key named `morning-briefing` needs only `read` to compare stored copies with their upstream sources. The same person can own both. Weighthouse identifies the credential used on a request. If two clients share a key, you can't distinguish them by that identity.

Use the [ten skills](../SKILLS.md#choose-a-skill) as instructions for your agent. The server checks the key on every tool call. If the agent recommends a model you want, you can queue it yourself or give the job to a separately authorized downloader.

For a first run, check **Settings / Agent keys / History** for the research key. You should see calls such as `library_list`, `search_models`, `model_details` and `plan_download`. With auditing enabled, [check the corresponding decisions](enterprise.md#check-an-agents-access) by key ID. A tool record can tell you which key requested a plan. The agent's ranking and reasoning stay in its report.

## Creating a key

In **Settings / Agent keys**, choose **Create key**, give it a recognizable name, check the owner, and select the scopes it needs. Choose **Mint key**. Store the token in your client's secret store before closing the dialog because Weighthouse only shows it once.

The `keys:admin` permission lets you manage keys across the installation. It doesn't give you the whole user directory. The owner supplies the account context for visibility. The key has its own scopes and never inherits the owner's role. Even a key owned by an administrator needs `queue` to queue a download.

| Scope | MCP tools or use |
| --- | --- |
| `search` | `search_models`, `model_details` on enabled upstream sources |
| `read` | `library_list`, `model_files`, `verify_copy`, `storage_locations`, `download_status`, `plan_download`, `check_updates` |
| `queue` | `queue_download`, `queue_update` |
| `mutate` | `move_copy`, `delete_files`, `delete_copy`, `rescan_storage` |
| `hub:read` | [Weighthouse Hub](hub.md) catalog, metadata and file listings |
| `hub:pull` | Weighthouse Hub file transfers, including HTTP Range requests |

A `read` key can contact an upstream source when planning a download or checking for updates. Keep this in mind if your goal is [no public egress](network.md#checking-a-closed-library).

Keys also work on application API routes. Both `search` and `read` map to `models:read` there. `queue` maps to `models:download`. `mutate` includes move, delete, scan, and note-writing permissions. Consider that broader access when deciding which routes a client should reach. MCP checks the individual tool scope. The [permissions matrix](rbac-matrix.md#mcp-tools) also shows the corresponding session permissions.

## MCP endpoint

Configure your client's Streamable HTTP transport with `https://hub.example.com/api/mcp` and an `Authorization: Bearer …` header. Substitute your server's hostname. Use HTTPS and keep the secret out of prompts, skill files and source control.

For a quick check, supply `WEIGHTHOUSE_URL` (the server origin without a trailing slash) and `WEIGHTHOUSE_KEY` in the client environment. These are example client variables. The server doesn't read them from your deployment configuration.

```bash
curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer ${WEIGHTHOUSE_KEY}" \
  -H 'Content-Type: application/json' \
  --data '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' \
  "${WEIGHTHOUSE_URL}/api/mcp"
```

Send one JSON-RPC 2.0 message per POST. The endpoint returns JSON. There's no persistent event stream. A signed-in browser session also needs its CSRF token on POST and uses role plus group permissions.

`tools/list` describes all tools, including ones the key can't call. For a new download, check the enabled source IDs and default in the reported schema. For an existing copy, take `source` and `repo_id` from `library_list`. Pass both on subsequent calls. If more than one visible copy matches, an omitted source can produce an ambiguity error. A disabled source's local files can still be inspected.

## Did the tool succeed?

Check HTTP status, then JSON-RPC `error`, then `result.isError`. An HTTP 200 can carry a denial. On success, read `result.structuredContent`. A queued job has its own outcome. Poll `download_status` with `download_id` set to `job.id`.

**Settings / Agent keys / History** shows the most recent 200 requests per key, including method, path, HTTP status and, for MCP, the tool and outcome. If you enable the [audit log](enterprise.md#the-audit-log), look for `mcp:<tool>` by key ID. A missing scope records `deny`. An authorized call that fails during execution records `allow` with reason `Tool execution failed`. Raw tool arguments and error text are omitted from that decision record.

## Rotating a key

Mint a replacement, switch the client, confirm a successful call under the new key, and then revoke the old one. Revocation blocks new requests and preserves history. Permanent deletion removes the key and its request history. The installation can have up to 64 active keys. A revoked key no longer occupies a slot.
