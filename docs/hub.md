# Weighthouse Hub

You already downloaded the model. Now your machine can pull it directly from your library, even if that machine doesn't have an account—or even network access to—the original model site.

Weighthouse Hub is an optional, authenticated, read-only interface to stored models. It shares the application's address and port. Clients that understand the supported Hugging Face or ModelScope routes can browse the catalog and retrieve files. Clients with direct access to your storage can still use ordinary paths.

## Why doesn't Weighthouse have a pull-through cache?

A request for a file is a request to read something in your library and shouldn't automatically grant permission to download a new model file into your library. Acquiring a new model is a separate decision. A typo in a deployment script shouldn't turn into a 180 GB download.

If the requested model is absent, Weighthouse Hub returns 404. There is no upstream fallback. You or an authorized agent can review a download plan, choose a revision and queue the transfer. Once the copy is available, the workload can pull it. If you operate an upstream mirror or cache, you can [configure it as a source](sources.md#configuration-details).

## Turn it on

Leave Weighthouse Hub off if all your machines already see the model directory. To serve clients, set these values in `.env`.

```dotenv
HUB_ENABLED=true
HUB_PROVIDERS=hf,modelscope
```

Use `hf` or `modelscope` alone to expose just that API. The default is both when enabled. Run `docker compose up -d` and check **Settings / Weighthouse Hub**. These switches are independent of your [download sources](sources.md). With Weighthouse Hub disabled its endpoints return 404.

1. Use HTTPS from the client to your [reverse proxy](network.md#reverse-proxy-checklist).
2. Under **Settings / Agent keys**, create a separate key for each consumer. Choose `hub:read` for discovery and metadata and `hub:pull` for file contents. Most download clients need both.
3. Give that client the local endpoint and its Weighthouse key. Keep your upstream credentials on the server.

Browser sessions use the signed-in account's permissions. A Weighthouse bearer key takes precedence over a browser cookie. Members and administrators have both Weighthouse Hub permissions by default. A viewer can receive them through a group. For a private upload, give the consumer's account or group `repo:read` for discovery and `repo:download` for file retrieval. Sharing an upload makes it visible across the installation. Its bytes still require download access. See [Accounts](accounts.md#uploads).

## Which revision does a client get?

**Weighthouse Hub serves the copy currently in the library.** In 2.2.0 a revision in the client's URL or query does **not** select a historical copy or reject a mismatch. A request naming commit A can receive the file stored at commit B.

Check the stored SHA before relying on a particular revision. A [partially updated copy](downloads.md#which-revision-is-on-disk) has no single SHA. Its files remain readable but Weighthouse Hub omits `X-Repo-Commit`. Clients that require a commit may fail. For a run that must use fixed inputs, finish the tracked update, check the manifest and keep the files stable during the run. Use an independent content check if your workflow requires one.

## What is served

### Hugging Face

| Route | Purpose | Gate |
| --- | --- | --- |
| `GET /api/models?search=&author=&limit=` | Search the served catalog | `hub:read` |
| `GET /api/models/{owner}/{name}` | Metadata including license, SHA and siblings | `hub:read` |
| `GET /api/models/{owner}/{name}/tree/{revision}[/{path}]` | File listing | `hub:read` |
| `GET/HEAD /{repo_id}/resolve/{revision}/{path}` | Bytes with `Range` (206), `ETag`, `Accept-Ranges` | `hub:pull` |
| `GET/HEAD /{repo_id}/raw/{revision}/{path}` | Alias for resolve | `hub:pull` |
| `GET/HEAD /resolve/{repo_id}/{revision}/{path}` | Alias for resolve | `hub:pull` |

### ModelScope

| Route | Purpose | Gate |
| --- | --- | --- |
| `GET /openapi/v1/models?page_number=&page_size=&search=` | Search with `owner`, `task` and `library` filters. Also accepts `PageNumber`, `PageSize` and `Search`. | `hub:read` |
| `GET /openapi/v1/models/{owner}/{name}` | Details (`readme` inline when the copy carries one) | `hub:read` |
| `GET /api/v1/models/{repo_id}/repo/files?Revision=&Recursive=` | File listing, legacy envelope (`Code`/`Data.Files`) | `hub:read` |
| `GET/HEAD /api/v1/models/{repo_id}/repo?Revision=&FilePath=` | Bytes with `Range` (206) — the exact URL `modelscope-hub` constructs | `hub:pull` |

The ModelScope routes serve models. The responses omit unavailable fields such as per-file `Sha256`. Download and like counts are zero. Neither interface offers upstream publishing, model execution, or the entire provider API.

## Try a client

Use a small, complete model already in the library. Set `WEIGHTHOUSE_URL` to the base address, for example `https://hub.example.com`, and supply `WEIGHTHOUSE_KEY` through your client's secret store or environment. Replace `acme/tiny` with its repository ID. Run these examples in separate empty working directories on the client.

**Hugging Face / one file**

```python
import os
from huggingface_hub import hf_hub_download

path = hf_hub_download(
    "acme/tiny", "config.json",
    endpoint=os.environ["WEIGHTHOUSE_URL"],
    token=os.environ["WEIGHTHOUSE_KEY"],
    local_dir="./tiny",
)
print(path)
```

**ModelScope / a complete snapshot**

```python
import os
from modelscope_hub.compat import snapshot_download

snapshot_download(
    "acme/tiny",
    endpoint=os.environ["WEIGHTHOUSE_URL"],
    token=os.environ["WEIGHTHOUSE_KEY"],
    cache_dir="./cache",
    local_dir="./tiny",
    max_workers=1,
)
```

These examples follow the [client integration tests](../backend/tests/test_ms_e2e.py). The [requirements](../backend/requirements.txt) pin `huggingface-hub` 1.24.0 and `modelscope-hub` 0.7.3. The tests retrieve a file and a small snapshot. Check any additional routes your particular runtime uses before deploying it.

## If a pull fails

| Response | Check |
| --- | --- |
| 401 | Use a valid Weighthouse key or session. |
| 403 | Check the required Weighthouse Hub scope or account permission. |
| 404 | Check the Weighthouse Hub and provider settings, repository visibility, upload grants, file path and local availability. Restore an evicted S3 copy before pulling its bytes. |
| 409 | Several visible sources have the same repository ID. The served URL doesn't select a source. Use a specific local path or choose an unambiguous copy. |
| 416 | Check the requested byte range against the file size. |

Upstream credentials won't authenticate a client to Weighthouse Hub. Dotfiles such as `.modelmanifest.json` are excluded from file delivery. Use the library interface to inspect a copy.

## Air-gap quickstart

Stage the installation, files, and application state using your approved transfer process. Follow [closed library setup](sources.md#running-without-an-upstream-the-closed-library) to disable every model source and [check the network boundary](network.md#checking-a-closed-library). Enable Weighthouse Hub and test a client on the internal network.

You can also configure a second Weighthouse instance to use the first as a source. Give it its own consumer key. With auditing enabled on the serving instance, look for `hub:read` and `hub:pull` decisions under that key. A successful authorization alone doesn't prove a transfer finished.
