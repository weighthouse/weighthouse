# Download sources

A *source* is an upstream catalog of model repositories. Hugging Face is the built-in default and doesn't needs to be configured. ModelScope can be enabled alongside it, or instead of it.

## Enabling ModelScope

Set these in `.env` and restart:

```dotenv
ENABLE_MODELSCOPE=true
MODELSCOPE_API_TOKEN=ms_your_read_token
```

A token that grants read scope is enough. Public repositories can be read anonymously, the token matters for repositories with access terms. Accept them on [modelscope.cn](https://modelscope.cn) while signed in, then store the token here; Weighthouse doesn't check for gated access before attempting a download, the hub does, same as when downloading from Hugging Face.

A few things worth knowing before you enable it:

- **Default branch.** ModelScope's default branch is `master`, not `main`. Pin a revision in the download payload to choose something else; a `main` entry is understood as the source's default branch.
- **Endpoints.** With no `MODELSCOPE_ENDPOINT` set, the app probes `modelscope.cn` once and falls back to `modelscope.ai`. Pin `MODELSCOPE_ENDPOINT=https://modelscope.cn` to skip the probe.
- **Token scope.** The token travels only to the ModelScope hub as a Bearer token with an `m_session_id` cookie, which mirrors how `modelscope-hub` authenticates. Redirects to the download CDN are followed anonymously—the token is stripped on any cross-host hop rather than forwarded.
- **No whoami.** ModelScope doesn't have a public endpoint that identifies an API token, so Weighthouse can't tell you whether or not your token is valid until a download fails. A `401` or `403` at queue time means the token is incorrect, or the repository's terms have not been accepted.
- **Feature parity.** ModelScope doesn't have either "trending" sort or parameter-count buckets in the ranking API; the Explore page hides those controls when ModelScope is the selected source. Sorting by downloads, likes, or recency works, as do the task and library filters.

`DISABLE_HUGGINGFACE=true` turns Weighthouse into a ModelScope-only deployment (HF stays available through `SOURCES_JSON` if you want it on a different endpoint). If you disable everything, the service will refuse to boot.

## Configuration details

Sources are configured in two layers, the first layer wins any conflicts:

1. `SOURCES_JSON` — a full replacement for the built-in registry, for custom endpoints and mirrors.
2. Environment variables for the built-ins.

Built-in profiles:

| Profile | Enabled | Notes |
|---|---|---|
| `huggingface` | Always, unless `DISABLE_HUGGINGFACE=true` | Endpoint from `HF_ENDPOINT`; token from `HF_TOKEN` |
| `modelscope` | Only with `ENABLE_MODELSCOPE=true` | Endpoint from `MODELSCOPE_ENDPOINT` (probed lazily when unset); token from `MODELSCOPE_API_TOKEN` (alias `MODELSCOPE_TOKEN`) |

`SOURCES_JSON` takes an array. Tokens are never taken inline — entries name the variable that holds the token:

```dotenv
SOURCES_JSON=[{"id":"modelscope","provider":"modelscope","display_name":"ModelScope","endpoint":"https://modelscope.cn","token_env":"MS_TOKEN","enabled":true},{"id":"huggingface","provider":"huggingface","display_name":"Hugging Face","enabled":true,"primary":true}]
```

Fields: `id` (lowercase slug, also used in the storage path), `provider` (`huggingface` or `modelscope` — selects the wire protocol), `display_name`, `endpoint` (optional), `token_env` (optional), `enabled` (default `true`), `primary` (defaults to Hugging Face, else the first enabled source). An unknown id, an inline token, or a `provider` other than `huggingface`/`modelscope` fails the boot with a precise message.

## Per-source identity

A copy is identified by `(source, repository)`. Notes, watches, saved entries, and update diffs attach to the copy, not to the repository name—the same `Qwen/Qwen4-35B-A3B` from Hugging Face and ModelScope are two independent entries with independent histories.

The Explore page carries a source switcher when more than one source is enabled. Cards and tables show a source badge; model page links pin `?source=<id>`. Downloading a repository you already store from another source still works (you get an extra copy), and the queue response says so ("Already stored from huggingface."). The model page links the sibling copy.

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

An installation with the pre-2.1.0 flat tree continues to work as expected—the indexer reads both shapes. To move from the old flat layout to the new source-nested layout, stop the service and run the migration tool:

For a Docker deployment, the migration runs inside a one-off container while the service is stopped:

```sh
docker compose stop weighthouse
docker compose run --rm weighthouse python -m app.layout_migration --dry-run
docker compose run --rm weighthouse python -m app.layout_migration --apply
docker compose start weighthouse
```

`compose run` uses the same image, volumes, environment, and service user as the running app, so file ownership is preserved. The one-off prints every planned move first; `--apply` then performs them, writing a journal at `data/layout-migration.jsonl`. Add `--hash-verify` to checksum every moved file (slow; use it for peace of mind).

From a source checkout with the service stopped, run the same tool from the repository root:

```sh
PYTHONPATH=backend python -m app.layout_migration --dry-run
PYTHONPATH=backend python -m app.layout_migration --apply
```

The tool holds a lock, refuses to run while downloads are active, verifies each copy before removing the original, and reconciles an interrupted run from its journal on the next invocation. Settings shows admins a migration banner while flat copies remain; the banner disappears when the indexer no longer finds them.

## Disabling a source later

Copies stored from a disabled source stay in the library, still annotated with their badge. Watches on that source silently stop being checked (the checker skips them rather than alarming you), update diffs refuse politely with a `409` and an explanation, and queued downloads from that source fail at the door. Notes, saved entries, and history remain intact. Re-enable the source to resume exactly where you left off — nothing is deleted or rewritten.
