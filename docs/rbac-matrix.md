# RBAC matrix

Generated from registered routes and tools. Role columns show defaults. Groups add permissions, and repository grants apply to individual uploads. Agent keys use their own scopes. Only `public` routes answer anonymous callers.

| Method | Path | Gate | Viewer | Member | Admin |
| --- | --- | --- | --- | --- | --- |
| PATCH | `/api/account/password` | self-service (no atom) | ✓ | ✓ | ✓ |
| GET | `/api/admin/atoms` | `users:admin` | ✗ | ✗ | ✓ |
| GET | `/api/admin/audit-events` | `audit:read` | ✗ | ✗ | ✓ |
| GET | `/api/admin/groups` | `users:admin` | ✗ | ✗ | ✓ |
| POST | `/api/admin/groups` | `users:admin` | ✗ | ✗ | ✓ |
| DELETE | `/api/admin/groups/{group_id}` | `users:admin` | ✗ | ✗ | ✓ |
| PATCH | `/api/admin/groups/{group_id}` | `users:admin` | ✗ | ✗ | ✓ |
| POST | `/api/admin/groups/{group_id}/members` | `users:admin` | ✗ | ✗ | ✓ |
| DELETE | `/api/admin/groups/{group_id}/members/{user_id}` | `users:admin` | ✗ | ✗ | ✓ |
| GET | `/api/admin/status` | `settings:admin` | ✗ | ✗ | ✓ |
| GET | `/api/agent-keys` | `keys:admin` | ✗ | ✗ | ✓ |
| POST | `/api/agent-keys` | `keys:admin` | ✗ | ✗ | ✓ |
| DELETE | `/api/agent-keys/{key_id}` | `keys:admin` | ✗ | ✗ | ✓ |
| GET | `/api/agent-keys/{key_id}/events` | `keys:admin` | ✗ | ✗ | ✓ |
| DELETE | `/api/agent-keys/{key_id}/purge` | `keys:admin` | ✗ | ✗ | ✓ |
| POST | `/api/auth/login` | public (unauthenticated) | ✓ | ✓ | ✓ |
| POST | `/api/auth/logout` | self-service (no atom) | ✓ | ✓ | ✓ |
| POST | `/api/auth/setup` | public (unauthenticated) | ✓ | ✓ | ✓ |
| GET | `/api/auth/status` | public (unauthenticated) | ✓ | ✓ | ✓ |
| GET | `/api/collections` | any signed-in | ✓ | ✓ | ✓ |
| POST | `/api/collections` | self-service (no atom) | ✓ | ✓ | ✓ |
| DELETE | `/api/collections/{collection_id}` | self-service (no atom) | ✓ | ✓ | ✓ |
| GET | `/api/downloads` | `models:read` | ✓ | ✓ | ✓ |
| POST | `/api/downloads` | `models:download` | ✗ | ✓ | ✓ |
| POST | `/api/downloads/clear` | `models:download` | ✗ | ✓ | ✓ |
| POST | `/api/downloads/pause-all` | `models:download` | ✗ | ✓ | ✓ |
| POST | `/api/downloads/resume-all` | `models:download` | ✗ | ✓ | ✓ |
| DELETE | `/api/downloads/{download_id}` | `models:download` | ✗ | ✓ | ✓ |
| GET | `/api/downloads/{download_id}` | `models:read` | ✓ | ✓ | ✓ |
| POST | `/api/downloads/{download_id}/cancel` | `models:download` | ✗ | ✓ | ✓ |
| POST | `/api/downloads/{download_id}/move-to-front` | `models:download` | ✗ | ✓ | ✓ |
| POST | `/api/downloads/{download_id}/pause` | `models:download` | ✗ | ✓ | ✓ |
| POST | `/api/downloads/{download_id}/restart` | `models:download` | ✗ | ✓ | ✓ |
| POST | `/api/downloads/{download_id}/resume` | `models:download` | ✗ | ✓ | ✓ |
| GET | `/api/groups` | any signed-in | ✓ | ✓ | ✓ |
| GET | `/api/health` | public (unauthenticated) | ✓ | ✓ | ✓ |
| GET | `/api/hub/gguf-range` | any signed-in | ✓ | ✓ | ✓ |
| GET | `/api/hub/models` | `models:read` | ✓ | ✓ | ✓ |
| GET | `/api/hub/models/{repo_id:path}` | `models:read` | ✓ | ✓ | ✓ |
| GET | `/api/local-models` | `models:read` | ✓ | ✓ | ✓ |
| POST | `/api/local-models/scan` | `library:scan` | ✗ | ✓ | ✓ |
| DELETE | `/api/local-models/{repo_id:path}` | `library:delete` | ✗ | ✓ | ✓ |
| GET | `/api/local-models/{repo_id:path}` | `models:read` | ✓ | ✓ | ✓ |
| DELETE | `/api/local-models/{repo_id:path}/cache` | `library:delete` | ✗ | ✓ | ✓ |
| GET | `/api/local-models/{repo_id:path}/card` | `models:read` | ✓ | ✓ | ✓ |
| GET | `/api/local-models/{repo_id:path}/deletion` | `models:read` | ✓ | ✓ | ✓ |
| POST | `/api/local-models/{repo_id:path}/deletion/files` | `library:delete` | ✗ | ✓ | ✓ |
| POST | `/api/local-models/{repo_id:path}/moves` | `library:move` | ✗ | ✓ | ✓ |
| GET | `/api/local-models/{repo_id:path}/notes` | `models:read` | ✓ | ✓ | ✓ |
| POST | `/api/local-models/{repo_id:path}/notes` | `notes:write` | ✗ | ✓ | ✓ |
| DELETE | `/api/local-models/{repo_id:path}/notes/{note_id}` | `notes:write` | ✗ | ✓ | ✓ |
| PATCH | `/api/local-models/{repo_id:path}/notes/{note_id}` | `notes:write` | ✗ | ✓ | ✓ |
| POST | `/api/local-models/{repo_id:path}/notes/{note_id}/pin` | `notes:write` | ✗ | ✓ | ✓ |
| POST | `/api/local-models/{repo_id:path}/notes/{note_id}/share` | `notes:write` | ✗ | ✓ | ✓ |
| POST | `/api/local-models/{repo_id:path}/restore` | `models:download` | ✗ | ✓ | ✓ |
| GET | `/api/local-models/{repo_id:path}/updates` | `models:read` | ✓ | ✓ | ✓ |
| POST | `/api/local-models/{repo_id:path}/updates/apply` | `models:download` | ✗ | ✓ | ✓ |
| GET | `/api/local-models/{repo_id:path}/verify` | `models:read` | ✓ | ✓ | ✓ |
| GET | `/api/locations` | `models:read` | ✓ | ✓ | ✓ |
| DELETE | `/api/mcp` | MCP / see tools below | ✓ | ✓ | ✓ |
| GET | `/api/mcp` | MCP / see tools below | ✓ | ✓ | ✓ |
| POST | `/api/mcp` | MCP / see tools below | ✓ | ✓ | ✓ |
| GET | `/api/me/atoms` | any signed-in | ✓ | ✓ | ✓ |
| GET | `/api/models` | `hub:read` | ✗ | ✓ | ✓ |
| GET | `/api/models/{repo_id:path}` | `hub:read` | ✗ | ✓ | ✓ |
| GET | `/api/models/{repo_id:path}/tree/{revision}` | `hub:read` | ✗ | ✓ | ✓ |
| GET | `/api/models/{repo_id:path}/tree/{revision}/{path:path}` | `hub:read` | ✗ | ✓ | ✓ |
| GET | `/api/preferences` | any signed-in | ✓ | ✓ | ✓ |
| PUT | `/api/preferences` | self-service (no atom) | ✓ | ✓ | ✓ |
| GET | `/api/saved-models` | any signed-in | ✓ | ✓ | ✓ |
| POST | `/api/saved-models` | self-service (no atom) | ✓ | ✓ | ✓ |
| DELETE | `/api/saved-models/{repo_id:path}` | self-service (no atom) | ✓ | ✓ | ✓ |
| DELETE | `/api/uploads/repositories` | `uploads:manage` | ✗ | ✓ | ✓ |
| GET | `/api/uploads/repositories` | any signed-in | ✓ | ✓ | ✓ |
| PATCH | `/api/uploads/repositories` | `uploads:manage` | ✗ | ✓ | ✓ |
| POST | `/api/uploads/repositories` | `uploads:create` | ✗ | ✓ | ✓ |
| PUT | `/api/uploads/repositories/files` | `uploads:create` | ✗ | ✓ | ✓ |
| GET | `/api/uploads/repositories/files/status` | any signed-in | ✓ | ✓ | ✓ |
| POST | `/api/uploads/repositories/finalize` | `uploads:create` | ✗ | ✓ | ✓ |
| DELETE | `/api/uploads/repositories/grants` | any signed-in | ✓ | ✓ | ✓ |
| GET | `/api/uploads/repositories/grants` | any signed-in | ✓ | ✓ | ✓ |
| POST | `/api/uploads/repositories/grants` | any signed-in | ✓ | ✓ | ✓ |
| GET | `/api/users` | any signed-in | ✓ | ✓ | ✓ |
| POST | `/api/users` | `users:admin` | ✗ | ✗ | ✓ |
| GET | `/api/v1/models/{repo_id:path}/repo` | `hub:pull` | ✗ | ✓ | ✓ |
| GET | `/api/v1/models/{repo_id:path}/repo/files` | `hub:read` | ✗ | ✓ | ✓ |
| GET | `/api/watches` | any signed-in | ✓ | ✓ | ✓ |
| POST | `/api/watches` | `models:download` | ✗ | ✓ | ✓ |
| POST | `/api/watches/check` | `models:download` | ✗ | ✓ | ✓ |
| DELETE | `/api/watches/{repo_id:path}` | `models:download` | ✗ | ✓ | ✓ |
| POST | `/api/watches/{repo_id:path}/seen` | self-service (no atom) | ✓ | ✓ | ✓ |
| GET | `/openapi/v1/models` | `hub:read` | ✗ | ✓ | ✓ |
| GET | `/openapi/v1/models/{owner}/{name}` | `hub:read` | ✗ | ✓ | ✓ |
| GET | `/resolve/{repo_id:path}/{revision}/{path:path}` | `hub:pull` | ✗ | ✓ | ✓ |
| GET | `/{repo_id:path}/raw/{revision}/{path:path}` | `hub:pull` | ✗ | ✓ | ✓ |
| GET | `/{repo_id:path}/resolve/{revision}/{path:path}` | `hub:pull` | ✗ | ✓ | ✓ |

## MCP tools

Session permissions include group membership. Each key needs the listed scope. Repository visibility still applies.

| Tool | Session permission | Key scope |
| --- | --- | --- |
| `search_models` | `models:read` | `search` |
| `model_details` | `models:read` | `search` |
| `library_list` | `models:read` | `read` |
| `model_files` | `models:read` | `read` |
| `check_updates` | `models:read` | `read` |
| `verify_copy` | `models:read` | `read` |
| `storage_locations` | `models:read` | `read` |
| `plan_download` | `models:read` | `read` |
| `queue_download` | `models:download` | `queue` |
| `download_status` | `models:read` | `read` |
| `queue_update` | `models:download` | `queue` |
| `move_copy` | `library:move` | `mutate` |
| `delete_files` | `library:delete` | `mutate` |
| `delete_copy` | `library:delete` | `mutate` |
| `rescan_storage` | `library:scan` | `mutate` |
