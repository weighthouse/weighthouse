# Security model and trust boundaries

Weighthouse manages a shared model library. If you're deciding who gets access, start with two questions: "Who can ask Weighthouse for a file?", and "Who can read that file from storage?"

## What are you trusting?

| Boundary | What to check |
| --- | --- |
| First run | Restrict access until you've created the first administrator. Anyone who connects first can attempt to set it up. If it's a shared server then keep accounts enabled. |
| Network | Terminate TLS at a trusted reverse proxy and restrict direct access to the application port. See [ports, routes and outbound connections](network.md). |
| Host and storage | Anyone who can read a mount or bucket directly can bypass application permissions and auditing. Give inference hosts read-only access where possible. Protect the database, backups, configuration, and logs separately. |
| Upstream sources | Weighthouse uses credentials configured on the server. A user allowed to download can bring files available to those credentials into a shared library. Review access to gated models before sharing a source. |
| Clients and agents | Treat API keys like passwords. A key authorizes actions even if a prompt told an agent to avoid them. Give each integration its own key and limit its scopes. |
| Model contents | Treat model cards, configuration, weights, and repository code as untrusted inputs. Review them before loading a model or enabling remote code in a runtime. |

## Who can do what?

**People.** Accounts are local. Passwords use salted scrypt hashes. Browser sessions use an HttpOnly cookie with `SameSite=Lax` and, by default, `Secure`. State-changing requests using a session require the CSRF token in `X-CSRF-Token`. Keep the HTTP development exception off when serving over HTTPS.

A user's permissions come from their role plus all of their access groups. Permissions are additive, i.e. a group cannot take delete access away from a member. Start with a viewer if you need a narrower set of permissions and add from there. [Accounts and uploads](accounts.md) covers grants on individual uploaded repositories.

**Agents.** A bearer key has its own scopes. The owner supplies the account context for visibility. An administrator's key with only `read` cannot administer the server. The [permissions matrix](rbac-matrix.md) lists the checks for routes and MCP tools. Read the [key scope notes](agent-api.md) before giving a key to a client.

**Weighthouse Hub clients.** [Weighthouse Hub](hub.md) is off by default. When enabled, a catalog lookup and a file transfer have separate permission checks. A request for a missing model does not start an upstream download. The server can still contact upstream sources for other reasons, including watch lists. For a disconnected installation, [disable upstream sources](sources.md#running-without-an-upstream-the-closed-library) and enforce the boundary on the network.

## What does verification prove?

- **A recorded revision** identifies the upstream snapshot used for a tracked download. A [partial update](downloads.md) can leave files from different revisions together. Weighthouse Hub serves the current stored copy even when a client requests a different revision.
- **Verify** compares local paths and sizes with the manifest. It can find a missing shard or a truncated file. A same-size replacement can pass. A clean report establishes neither publisher identity nor safety.
- **Audit verification** checks continuity of the retained decision records and their checkpoint. Someone with write access to the database could rewrite the chain. Keep independent records if you need to detect that. See [verification and retention](enterprise.md#verification-and-retention).

The optional audit log records authorization decisions. A successful decision alone doesn't tell you whether a job finished. Direct reads of the NAS, use of a downloaded file, and actions inside an inference engine are all outside of Weighthouse's view.

## What do we test?

The tests are part of the repository. For an independent review, start with the areas that matter to your installation.

- [Application authentication](../backend/tests/test_app_auth.py), [security defaults](../backend/tests/test_security_posture.py) and [repository grants](../backend/tests/test_grants.py)
- [Weighthouse Hub permissions and file serving](../backend/tests/test_hub.py), [client compatibility](../backend/tests/test_ms_e2e.py) and [source routing](../backend/tests/test_profile_routing.py)
- [Partial updates](../backend/tests/test_partial_updates.py), [audit records](../backend/tests/test_audit.py), [audit verification](../backend/tests/test_audit_verify.py) and [PostgreSQL](../backend/tests/test_postgres.py)

Development CI runs the backend tests, frontend tests and build, and checks dependencies with `pip-audit` and `npm audit`. The [published image workflow](../.github/workflows/image-ghcr.yml) also smoke-tests the image. [Development](development.md) explains how to repeat the checks. They cover specific behaviors and advisories known at the time of the scan. Review the image you deploy, your own configuration, and the surrounding infrastructure.

Please use the [private reporting instructions](../SECURITY.md) for suspected vulnerabilities.
