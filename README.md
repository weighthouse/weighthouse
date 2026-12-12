<p align="center">
  <img src="frontend/public/brand-mark.svg" width="92" alt="Weighthouse">
</p>

<h1 align="center">Weighthouse</h1>

<p align="center">
  <b>A self-hosted model library.</b><br>
  Download Hugging Face or ModelScope models onto storage you control. Pin revisions, verify local copies, track upstream changes, and move models between storage locations. Use the web interface yourself, or give AI agents scoped access through the built-in MCP server and API.
</p>

![Weighthouse Library filtered to speech models, showing local sizes, file counts, and available updates](docs/images/library-speech-models.png)

<table>
  <tr>
    <td width="50%" valign="top"><strong>Managed downloads</strong><br>Full repositories or selected files, with retries, restart recovery, and optional Xet.</td>
    <td width="50%" valign="top"><strong>Agent operations</strong><br>Built-in MCP and API, with scoped keys for model discovery, downloads, verification, and moves.</td>
  </tr>
  <tr>
    <td valign="top"><strong>Revision tracking</strong><br>Pin revisions, verify local copies, and review upstream file changes before updating.</td>
    <td valign="top"><strong>Storage locations</strong><br>Move managed models between named filesystem locations; optional S3-compatible backend.</td>
  </tr>
  <tr>
    <td valign="top"><strong>Model discovery</strong><br>Search and filter Hugging Face or ModelScope repositories; inspect GGUF metadata without downloading weights.</td>
    <td valign="top"><strong>Library organization</strong><br> models already on disk; save Hub models, organize collections, and keep per-model notes.</td>
  </tr>
  <tr>
    <td valign="top"><strong>Multi-user</strong><br>A shared managed library with personal collections, shared notes, and private uploads.</td>
    <td valign="top"><strong>One container</strong><br> Docker Compose deployment, with SQLite by default and optional PostgreSQL.</td>
  </tr>
</table>


## Run it

Weighthouse ships as a container. You need Docker and two host directories: one for model files, one for application state. The defaults are `./models` and `./data`.

```bash
mkdir weighthouse && cd weighthouse
curl -fLO https://raw.githubusercontent.com/weighthouse/weighthouse/main/docker-compose.yml
curl -fL -o .env https://raw.githubusercontent.com/weighthouse/weighthouse/main/.env.example
```

Edit `.env` — `MODEL_STORAGE_PATH` is the host directory that holds your models — then:

```bash
docker compose up -d
```

Open `http://localhost:7860`, or use your server's address if running remotely. On your first visit, you'll be prompted to create the administrator account. Additional accounts can be added from Settings.

Session cookies are marked Secure by default. For HTTP-only deployments on a trusted network, set `ALLOW_INSECURE_COOKIES=true` in `.env`. Use HTTPS for deployments accessible outside your trusted network.

Windows users can run Weighthouse with Docker Desktop using the helpers in [deploy/desktop](deploy/desktop).

## Upgrading from ModelHarbor

All you need to do is pull the new Docker image. If you use the default SQLite database, then Weighthouse automatically copies your library database (modelharbor.sqlite3) to library.sqlite3 (in the same data directory). The original modelharbor.sqlite3 stays as a backup; feel free to delete it whenever you're ready. If you use Postgres, no changes are required.

## Documentation

| | |
|---|---|
| [Deployment](deploy/README.md) | How to deploy Weighthouse using Docker Compose, Docker Desktop, or compiling from source |
| [Sources](docs/sources.md) | Hugging Face and ModelScope, what a source is, per-source copies, the nested storage layout |
| [Storage](docs/storage.md) | The model folder, hand-added models (uploads), named locations, S3 storage, moving a host, backups |
| [Downloads](docs/downloads.md) | Download modes, gated models, watchlist and updates, GGUF inspection |
| [Accounts](docs/accounts.md) | Members, saved models and notes, local uploads |
| [PostgreSQL](docs/postgres.md) | Running the metadata database on PostgreSQL |
| [Agent API](docs/agent-api.md) | API keys and the MCP endpoint for local agents |
| [Development](docs/development.md) | Running from a source checkout, tests |

## What's new in 2.1.0

- ModelScope as a first-class source alongside Hugging Face. Enable it with `ENABLE_MODELSCOPE=true` and `MODELSCOPE_API_TOKEN`; opt out of Hugging Face with `DISABLE_HUGGINGFACE=true`. Sources carry their own identity end to end — copies, notes, watches, saved entries, and update diffs are scoped per source — and the Explore page offers a source switcher whose controls adapt to the active source's capabilities. See docs/sources.md.
- The library list can be filtered by source.
- The model page links copies of the same repository stored from other sources, and the Explore download path notes when you've already downloaded the repository from another source.
- Storage now nests repositories under their source (`models/huggingface/...`, `models/modelscope/...`, `models/user-upload/...`). Flat layouts keep working; the indexer reads both layouts.
- A one-shot migration tool nests pre-existing flat model copies into the per-source layout (`python -m app.layout_migration`). Settings pane has a warning banner about the pre-2.1.0 layout for administrators that disappears once they've migrated. The migration tool supports a non-destructive ``--dry-run` option.

### Changed

- Source selection flows through downloads, watches, saved models, and the local-model API. Ambiguous repository names resolve to the requested copy via `?source=` and report the candidates when they do not.
- Each source publishes capability flags in `/api/health`; the UI shows only the controls the selected source supports (i.e., for ModelScope: no trending sort, no parameter buckets).
- Explore page filter & view preference state automatically saved

See the [full changelog](CHANGELOG.md) for details and earlier releases.

## License

Weighthouse is released under the MIT License (see `LICENSE`). It is based on the open-source [HuggingHack](https://github.com/tyedalwaves/HuggingHack) project.

## AI assistance

toks.love developed Weighthouse with AI assistance. toks.love owns the code, as well as any mistakes or omissions.