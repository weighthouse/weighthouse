# Upgrading Weighthouse

**Already running 2.1 on a NAS? Leave the models where they are.** Update your Compose configuration and image. You can continue to use your existing directory tree.

## What do I need to do?

| Where you're starting | What to do | What happens to your data |
| --- | --- | --- |
| Weighthouse 2.1.x | Follow the [normal upgrade](#normal-compose-upgrade). Review keys and any automation below. | The database schema updates on startup. Weighthouse Hub and audit log stay off unless you enable them. |
| A library with the original `owner/model` directories | Keep using them. [Reorganizing the folders](#optional-folder-reorganization) is optional. | New downloads use the source folder. Tracked updates use the indexed location of the existing copy. |
| ModelHarbor with SQLite | Stop the old service and keep the same model and data mounts. Start Weighthouse with the new Compose configuration. | On first use, Weighthouse [copies the database](#coming-from-modelharbor). The original stays in place. |
| ModelHarbor with external PostgreSQL | Keep the same `DATABASE_URL` and stop the old service first. | The application uses your existing database. |
| ModelHarbor 1.3.x with the bundled PostgreSQL service | Follow the [volume instructions](postgres.md#coming-from-13x-on-the-overlay) **before** starting the renamed project. | The Compose project name changed. Pointing at a fresh volume would give you an empty database. |

More than one row can apply. The database rename and the folder layout are independent.

## Normal Compose upgrade

1. Let transfers finish. Record the image version and the files you use to start Compose. [Back up the library and application state](storage.md#what-to-back-up) together. Keep a copy of your existing Compose files and `.env`.
2. Compare your files with the [Compose file](../docker-compose.yml) and [environment template](../.env.example) for the release you're installing. Keep your own paths, overrides, credentials, database, and port bindings. Bring over the image tag **and the environment mappings**. A new setting in `.env` only reaches the container if Compose passes it through.
3. From your deployment directory, run the commands below. If you use the PostgreSQL overlay or other overrides, use the `-f` arguments on **every** command, including the optional maintenance commands on this page.

```sh
docker compose config --quiet
docker compose pull weighthouse
docker compose up -d
docker compose ps
```

4. Sign in and check the running version via Settings. Open a familiar model, confirm its source and location, and check a watch or saved item. If you've enabled auditing, make a fresh request and [verify the log](enterprise.md#verification-and-retention).

If you see the first-account setup screen on an established installation, stop and check the data mount, database URL, and volume names before creating another account. A storage scan can't reconstruct users or ownership.

For rollback, stop the new service and restore the previous image, configuration, and matching data backup together. Keep new model files and any changes made since the backup separate until you've reconciled them.

## Changes to check in 2.2.0

- **Automation.** Agent keys use their own scopes. An admin-owned key doesn't inherit admin access. Check [the tool matrix](rbac-matrix.md#mcp-tools) and the keys you use. A user with delegated `users:admin` can manage groups and see the full directory.
- **S3.** New writes separate sources. An old flat prefix can coexist with a new prefix after sync. Check [the S3 paths](storage.md#s3-compatible-storage) and budget for both. If you previously synced same-named copies from different sources to one flat prefix, check the objects against your backups. Upgrading can't reconstruct overwritten objects.
- **Partial updates.** A new tracked update can leave a copy without a single pinned SHA. Check [what the manifest records](downloads.md#which-revision-is-on-disk) before assuming every copy has one. This release doesn't reconstruct earlier download history.
- **API clients.** The application no longer publishes `/openapi.json`. Use the [route inventory](network.md#which-urls-should-the-proxy-pass) and [permissions matrix](rbac-matrix.md).

## Coming from ModelHarbor

With SQLite, keep the entire `data` directory, including any SQLite sidecar files. When `library.sqlite3` is absent and `modelharbor.sqlite3` is present, startup copies the old database and its sidecars and checks the copy with SQLite. An empty or corrupt legacy database stops the migration. The original remains available. Once `library.sqlite3` exists, it always takes precedence.

The old file is a snapshot of the transition. It won't receive subsequent changes. Back up the active database.

## Optional folder reorganization

If you like all your Hugging Face copies under `huggingface/`, you can move the older folders there in one pass. This changes paths. Check any scripts, mounts and inference commands that use those paths first. The tool operates on indexed directories, independently of the [S3 object layout](storage.md#s3-compatible-storage).

Finish or cancel outstanding jobs, including paused ones. Check that all named locations are mounted, back up your data, and stop the application. Leave the database available. Preview the plan first.

```sh
docker compose stop weighthouse
docker compose run --rm --no-deps weighthouse python -m app.layout_migration --dry-run
```

Review every source and destination. Missing directories are skipped and a destination collision stops the operation. If you're happy with the plan, apply it and restart.

```sh
docker compose run --rm --no-deps weighthouse python -m app.layout_migration --apply
docker compose up -d
```

The tool journals moves in `data/layout-migration.jsonl`. After an interruption, keep the journal and rerun `--apply` with the same configuration to reconcile completed moves. For a cross-filesystem copy, add `--hash-verify` to compare file contents during the move. This can take a while. It compares the source and destination of that move only.

From a source checkout, use the same database, data directory and storage settings as the stopped service. Run `PYTHONPATH=backend python -m app.layout_migration --dry-run` from the repository root and substitute `--apply` after review.
