# Download sources

A *source* is an upstream catalog of model repositories. Hugging Face is the built-in default and doesn't need to be configured. ModelScope can be enabled alongside it, or instead of it.

## Enabling ModelScope

Set these in `.env` and run `docker compose up -d` to apply them.

```dotenv
ENABLE_MODELSCOPE=true
MODELSCOPE_API_TOKEN=ms_your_read_token
```

Use a read token for gated models. Accept the model's terms on the source site first. The provider can still refuse a transfer. Other useful differences when switching between sources include the following.

- ModelScope defaults to `master`. A request for `main` uses the source's default branch.
- With no `MODELSCOPE_ENDPOINT`, the app probes `modelscope.cn` on first use and can fall back to `modelscope.ai`. Pin the endpoint to skip detection. Review [outbound destinations](network.md#what-leaves-the-server) for restricted networks.
- A ModelScope token can't be confirmed through a public identity lookup. Check the credential and the model's terms if the provider returns 401 or 403.
- The Models page adapts to the active provider. ModelScope doesn't offer trending sort or parameter-count buckets.

For ModelScope only, set `ENABLE_MODELSCOPE=true` and `DISABLE_HUGGINGFACE=true` with `SOURCES_JSON` unset.

## Running without an upstream (the closed library)

You can start Weighthouse with every upstream model source disabled. For the built-in sources, use these settings in `.env`.

```dotenv
DISABLE_HUGGINGFACE=true
ENABLE_MODELSCOPE=false
SOURCES_JSON=
```

A nonempty `SOURCES_JSON` replaces the built-ins. If you keep a custom registry, set `"enabled": false` on **every** entry instead. Check for shell overrides as well.

Run `docker compose up -d`. In `GET /api/health`, confirm `primary_source` is `null` and every entry in `sources` has `enabled: false`. You can still browse and verify stored copies. Upstream searches, update checks, and new upstream downloads are unavailable. To serve stored models to other clients, enable [Weighthouse Hub](hub.md) separately.

This controls the application's model sources. Enforce a network air gap at the network boundary, accounting for any external storage and other services your installation uses.

## Configuration details

With the built-in registry, `HF_ENDPOINT` defaults to `https://huggingface.co` and `HF_TOKEN` supplies the credential. ModelScope uses `MODELSCOPE_ENDPOINT` and `MODELSCOPE_API_TOKEN` (`MODELSCOPE_TOKEN` is an alias).

A nonempty `SOURCES_JSON` replaces the registry. For example, to use an internal HF-compatible catalog alongside ModelScope, set the following in `.env`.

```dotenv
SOURCES_JSON='[{"id":"lab","provider":"huggingface","display_name":"Lab","endpoint":"https://hub.example.com","token_env":"LAB_TOKEN","primary":true},{"id":"modelscope","provider":"modelscope","token_env":"MODELSCOPE_API_TOKEN"}]'
```

`id` is the stable name used in storage and API requests. `provider` selects the protocol. Each enabled entry uses its own endpoint and credential. Set `primary` explicitly when the default matters. You can disable an entry with `"enabled":false`.

Give `token_env` the **name** of a variable. Store the secret separately. For a custom name such as `LAB_TOKEN`, add `LAB_TOKEN: "${LAB_TOKEN:-}"` to the service's `environment` mapping in Compose as well as setting its value in `.env`. Check the destination before assigning a credential. For another Weighthouse instance use a [Weighthouse consumer key](hub.md#turn-it-on) issued there.

## Per-source identity

Weighthouse identifies a copy by `source` and `repo_id`. The same `acme/tiny` from Hugging Face and ModelScope has two independent library entries. Notes, watches, saved items, and update diffs follow the selected source. Use the source badge on the Models page or pass `source` to [MCP tools](agent-api.md). When several visible copies match, the served [Weighthouse Hub](hub.md) doesn't yet have a source selector and can return 409.

## Storage layout

Downloads, uploads, and the indexer nest repositories under their source:

```text
models/
  huggingface/
    organization/repository/
  modelscope/
    organization/repository/
  user-upload/
    your-username/your-repository/
```

Existing flat directories still work. There's no need to move a model to get updates. See [optional folder reorganization](upgrading.md#optional-folder-reorganization) for a preview and the one-time move procedure.

## Disabling a source later

The library keeps its copies, notes, saved items, and history. Watch list items for that source stop polling. Update checks return 409 and new upstream transfers need an enabled source. Restore the source ID to resume checking it.