# Reviewing a shared installation

## Before opening access

1. [Start the service](../README.md#run-it) on a restricted network. Claim the first administrator account. Keep accounts enabled and put HTTPS in front of the application.
2. Review the [security model](security.md) and [network requirements](network.md) with whoever manages storage, firewalls, and proxies. Include direct access to the files and any shared upstream credentials.
3. Check the running version, database, and sources in Settings. Decide how to [back up the library](storage.md), including the metadata database. [PostgreSQL](postgres.md) is optional.
4. Decide whether clients need the [Weighthouse Hub](hub.md). Leave it off if they already read the model directory directly. A shared mount bypasses Weighthouse Hub permissions and logging.
5. Decide whether to retain authorization decisions. Logging is off by default. For a Compose installation, set `AUDIT_LOG_ENABLED=true` in `.env` and run `docker compose up -d`. Check **Settings / Audit log** for the effective settings and if they differ, check that your Compose file passes the new variables into the container.

Configure Weighthouse Hub and auditing on the server. Settings shows you what's running. For an existing installation, check [Upgrading](upgrading.md) first.

## The audit log

One request can involve multiple authorization decisions. Use `request_id` to group them. A decision records whether the caller had permission. An authorized MCP operation can still fail. In that case the outcome is `allow` and the reason is `Tool execution failed`. See [agent auditing](agent-api.md).

Accounts with `audit:read` can inspect recent decisions in Settings / Audit log or through `GET /api/admin/audit-events?limit=100`. Viewing the server configuration also requires `settings:admin`.

### Collecting JSON lines

Enable both settings and reapply the configuration.

```dotenv
AUDIT_LOG_ENABLED=true
AUDIT_LOG_STDOUT=true
```

Collect the application's standard output. If your container runtime wraps each line, extract its message first. Parse JSON and select records with `event` equal to `audit`. Other process messages can share the stream. Each audit line contains the fields of one committed database row.

| Fields | How to use them |
| --- | --- |
| `occurred_at`, `seq` | UTC event time and database sequence number. Sort by sequence within one installation. |
| `principal_kind`, `principal_id` | The user or agent key that acted. The ID may be null when identity is unknown. |
| `action`, `resource` | The decision being made and its target, when available. |
| `outcome`, `reason` | `allow` or `deny` and optional context. |
| `request_id`, `client_ip` | Request correlation and the client address recorded by Weighthouse, when available. |
| `prev_hash`, `hash` | The preceding and current chain hashes. |

Attach an installation label in your collector. Keep the original fields intact and restrict access to the output. It can include IP addresses, identities, and private repository names. The collector has its own retention period.

Emission follows database commit. Concurrent requests can reach the collector out of order, and interrupted delivery has no replay guarantee. Keep an independent copy if you need to detect removal of the newest events or a rewrite of the database.

### Verification and retention

**Confirm a fresh decision.** As an administrator, open **Settings / System status** and then **Settings / Audit log**. Find the recent `settings:admin` decision for `/api/admin/status` with your identity and timestamp. If exporting, match its request ID in the collector. A successful check on an empty log doesn't tell you whether logging is actually active.

On each append, `AUDIT_RETENTION_DAYS` (default 90) expires consecutive events from the start of the log. Weighthouse saves the sequence number and hash of the last expired event in the same transaction. The verifier checks the remaining events against that checkpoint. Back up the checkpoint with the database.

Verification covers the retained events only. A log that was already truncated before checkpoints were available has no trusted starting point. The verifier reports that broken link and pruning stops until the chain can be verified.

To verify after a restore or incident, run

```bash
python -m app.audit_verify
```

For a running Compose service, use `docker compose exec weighthouse python -m app.audit_verify`. Use the same Compose files you deployed with so the command reads the intended database.

Exit `0` means the retained chain verified or the log was empty. Check the event count. Exit `1` indicates a broken chain or invalid checkpoint, and `2` indicates a read failure. Investigate either before relying on the log.

## Groups and grants

Suppose a research group needs to queue downloads, but only the lab manager should be able to delete models. Create **viewer** accounts for the researchers. In **Settings / Access groups**, give their group `models:download`. Check **Settings / My account** as one of the researchers. A member already has delete permission, so adding the same group to a member would leave that permission in place.

For a private fine-tune, use **Uploads / Grants** to give the group access to that particular repository. Check visibility and download access separately. See [accounts and uploads](accounts.md) and the [permissions matrix](rbac-matrix.md).

## Check an agent's access

1. Create a dedicated [agent key](agent-api.md) with **only** `read` selected. Connect using that key without a browser session.
2. Call `library_list`. An empty list is a successful result on a new installation.
3. Call `search_models` with a query. Expect a denial for the missing `search` scope. This checks authorization before a source search runs.
4. In **Settings / Agent keys / History**, look for the two tool outcomes. With audit logging enabled, find `mcp:library_list` and `mcp:search_models` under the same key ID. Expect `allow` followed by `deny`. Verify both records reached the collector if you enabled export.
5. Revoke the test key. A new request using it should fail authentication.

See the [agent workflows](../SKILLS.md) for examples you can adapt to your own library.
