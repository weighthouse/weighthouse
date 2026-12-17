# Network requirements and data flows

Weighthouse listens on **one HTTP port, TCP 7860**, in the standard container. The browser, REST clients, agents, and optional Weighthouse Hub share it. A NAS running SQLite with a local model folder doesn't need a separate database listener, inference endpoint, or even a connection to a GPU.

Start with the flows for your installation. A library that only serves stored models can leave out both public model sources.

## Which ports do I need?

| Initiator | Destination | Default transport | When |
| --- | --- | --- | --- |
| Local browser | Published application port | HTTP / TCP 7860 | Local-only installation |
| Users, agents, and Weighthouse Hub clients | Your reverse proxy | HTTPS / TCP 443 | Shared deployment with TLS at the proxy |
| Reverse proxy | Weighthouse | HTTP / TCP 7860 | Private backend connection |
| Container health check | `127.0.0.1:7860/api/health` | HTTP / TCP 7860 | Inside the container every 30 seconds in Compose |
| Weighthouse and its transfer workers | Hugging Face and file hosts | HTTPS / TCP 443 | Default source |
| Weighthouse and its transfer workers | ModelScope and file hosts | HTTPS / TCP 443 | Optional source |
| Weighthouse | Your configured mirror, including another Weighthouse Hub | Configured URL and port | Custom source |
| Weighthouse | PostgreSQL | TCP 5432 in the overlay | Optional. SQLite uses files. |
| Weighthouse | S3 or a compatible object store | Usually HTTPS / TCP 443 | Optional. Use your actual endpoint and region. |
| Log collector | Your SIEM | Collector configuration | Optional. Weighthouse writes audit JSON to stdout and doesn't open SIEM connection. |

**The first person to complete setup creates the administrator.** The default Compose setting `APP_PORT=7860` [publishes to all host addresses by default](https://docs.docker.com/engine/network/port-publishing/). For local access or a proxy running directly on the same host, set `APP_PORT=127.0.0.1:7860` before starting. A separate proxy needs a reachable private address. Limit backend access to that proxy and keep the database private. The [PostgreSQL overlay](../docker-compose.postgres.yml) doesn't publish port 5432 on the host.

Account separately for DNS resolution, routes to an organization's proxy, and any NAS mounts. For instance, if the host mounts NFS and passes a directory into the container, the **host** needs the NFS connection. The app just sees a path. Use your storage server's protocol and ports.

## What leaves the server?

| Activity | Destination and data | Control |
| --- | --- | --- |
| Search, card display, and GGUF inspection | Selected source receives search terms, filters, repository IDs, revisions, or paths. Inspection can read byte ranges. | [Source profiles](sources.md) and their read credentials |
| Watches and update comparisons | Repository and revision lookups, including background checks without an open browser | Watch subscriptions and `WATCH_POLL_MINUTES` (120 by default) |
| Download planning and transfers | Source requests identify selected models and files. File hosts can receive redirected requests and signed URLs. Model data flows back to the server. | Source endpoint, credential, and transfer settings |
| Uploads and storage | A browser sends the selected files to Weighthouse. With S3 enabled, objects, and manifests can leave the host. Health checks can list a bucket prefix, even while idle. | Storage backend, bucket policy, endpoint, and [mounts](storage.md) |
| Database operations | An external database receives application state, including identities, notes, repository metadata, and enabled audit records | `DATABASE_URL` and database transport policy |
| Agent access | The MCP client receives tool results, which can include private filenames, paths, and repository metadata. Its model provider may receive those results. | Agent host, provider policy, owner visibility, and key scopes |
| Log collection | An external collector can receive identities, repository names, client IPs, and decisions | [Audit output and retention](enterprise.md#collecting-json-lines) |

A read-only operation can make network requests. For example, `check_updates` and `plan_download` both need a source. Opening a model page can fetch upstream details. A request to **Weighthouse Hub** for a missing model never starts a download by design; orchestrating it with an agent is the recommended method.

### Source destinations

- **Hugging Face** uses `huggingface.co` by default. File redirects can reach additional storage and CDN hosts. Use the provider's [current firewall list](https://huggingface.co/docs/hub/main/models-downloading#downloading-behind-a-proxy-or-firewall) for your region. `ENABLE_XET=1` enables the native Xet client. Leaving it off doesn't confine HTTP downloads to one hostname.
- **ModelScope** is off by default. With `ENABLE_MODELSCOPE=true` and no explicit endpoint, detection starts at `modelscope.cn` and can fall back to `modelscope.ai`. Use `MODELSCOPE_ENDPOINT` to select a site. File transfers can follow redirects to storage hosts.
- **Private sources** can replace the defaults. Check the effective profiles and any file destinations they return. Verify a small download as well as a search when testing an allowlist.
- **Object storage** may use a bucket-specific hostname. Include any identity or token service your chosen credential provider uses. Confirm permitted destinations with your storage administrator.

### What about the browser?

The browser connects to your Weighthouse URL. Model cards can also contain externally hosted images and badges. The default Content Security Policy permits HTTPS images, including on a cached card. A workstation can therefore contact another host even with upstream model sources disabled on the server. External documentation links also open on the reader's device.

For a restricted site, review browser egress separately. An administrator can restrict `img-src` to `'self' data:` in a complete Content Security Policy. Retain the other directives and test rendering. If you set `CONTENT_SECURITY_POLICY` on the application, pass it through the service environment explicitly: the stock Compose file doesn't map that variable.

### Installation and upgrades

A typical installation fetches configuration from `raw.githubusercontent.com` and the image from `ghcr.io`. The PostgreSQL overlay also pulls a PostgreSQL image. Registries can use additional authentication and file hosts. Source builds also fetch base images and Python and npm dependencies. For an isolated installation, stage those artifacts outside the boundary and use your approved transfer process. The running application doesn't need a registry connection to serve a local model.

## Which URLs should the proxy pass?

The [generated permissions matrix](rbac-matrix.md) lists application methods, paths and role requirements. Use it alongside this table. The matrix omits `HEAD` and `OPTIONS`, static files and the operational details below. A path prefix on its own doesn't tell you whether a request can change data.

| Paths | Purpose |
| --- | --- |
| `/` and frontend assets | Browser interface |
| `/api/health`, `/api/auth/status`, `/api/auth/setup`, `/api/auth/login` | Health and authentication bootstrap. Setup works only before an owner exists. |
| `/api/auth/logout`, `/api/account/password`, `/api/preferences`, `/api/me/atoms` | Session and personal settings |
| `/api/hub/models`, `/api/hub/gguf-range` | **Upstream** search, details, and inspection |
| `/api/local-models`, `/api/locations`, `/api/downloads`, `/api/watches` | Library, notes, storage, transfers, and updates |
| `/api/saved-models`, `/api/collections`, `/api/groups` | Saved items, collections, and the group directory |
| `/api/uploads/repositories` and its subpaths | Uploaded files, metadata, and grants |
| `/api/users`, `/api/admin/*`, `/api/agent-keys` and its subpaths | Directory, administration, audit, and keys |
| `/api/mcp` | Agent requests. JSON-RPC over `POST`, authenticated `DELETE` returns 204 and authenticated `GET` returns 405. No SSE stream. |
| `/api/models`, `/openapi/v1/models`, `/api/v1/models/*` and file paths below | **Downstream** Weighthouse Hub clients, only when enabled |

For a Weighthouse Hub-only proxy rule use the [Weighthouse Hub route table](hub.md#what-is-served). Hugging Face file URLs include `/{owner}/{name}/resolve/…`, `/{owner}/{name}/raw/…` and `/resolve/…` **outside** `/api`. ModelScope also uses query parameters to select a file. Preserve paths, case, and query strings. Test a real client with a scoped key. A blanket rule for `/api/*` exposes additional application routes and misses some file requests.

## Reverse proxy checklist

- Terminate TLS at your ingress. Preserve the original host, scheme, and browser `Origin`. Replace client-supplied forwarding headers with values from your trusted proxy chain. The image's [Uvicorn proxy trust](https://uvicorn.dev/settings/#http) includes loopback and the private IPv4 ranges. Narrow `FORWARDED_ALLOW_IPS` in the container environment to your proxies. Check the recorded IP with a known request.
- Preserve `Authorization` for bearer clients, and cookies, `Set-Cookie` and `X-CSRF-Token` for the UI. Redact credentials, sensitive URLs, and payloads from logs. Keep authenticated responses out of shared caches.
- Accept `PUT` uploads with `Upload-Offset`. Size the body limit for a chunk (`UPLOAD_CHUNK_MB` defaults to 8 MiB) and allow time for slow transfers. `MAX_UPLOAD_SIZE_GB` applies to the upload separately.
- Pass `GET` and `HEAD` on file routes and preserve `Range`, `Content-Range`, `Accept-Ranges` and `ETag`. Expect 206 for a valid partial response. Test streaming and timeouts with a representative file.
- Apply site-specific traffic limits at ingress. An agent can perform reads and writes through the same `POST /api/mcp`. Use [tool scopes](agent-api.md) to distinguish them.

## Checking a closed library

Follow [closed library setup](sources.md#running-without-an-upstream-the-closed-library). With public egress blocked, check the effective sources in `/api/health`. Browse an existing model, verify a local copy, and pull a test file through the enabled Weighthouse Hub. Try an absent repository with an authorized client. Expect 404 and no download job in the queue. Check network logs for the server **and** the browser, including an idle health check. Account for any private database, storage, and logging traffic you retained.
