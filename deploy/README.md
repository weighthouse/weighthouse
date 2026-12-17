# Deployment

## Docker Compose on a server

Follow [Run it](../README.md#run-it) for the two-file install. Pick the host address before the first start. You can run Weighthouse on a NAS without a GPU. A mounted share must be available on the Docker host and writable by the container user (`PUID` and `PGID` default to `1000`).

The standard mounts are `MODEL_STORAGE_PATH` at `/models` and `./data` at `/data`. The service uses SQLite by default. See [additional disks](../docs/storage.md#named-locations), [PostgreSQL](../docs/postgres.md) and [network requirements](../docs/network.md) for other configurations.

Compose reads `.env` when it creates the container. Use `docker compose up -d` after edits. A restart alone doesn't apply new environment values. See [Upgrading](../docs/upgrading.md) before replacing your Compose file.

## Windows desktop helpers

For Docker Desktop, use the [batch files](desktop/) with a source checkout. Put them beside `docker-compose.yml` and `.env.example` in the repository root. They run from their own directory. Start creates `.env` if absent, builds the image and opens `http://localhost:7860`. Stop shuts down the Compose project.

For a local-only install, copy `.env.example` to `.env` and set `APP_PORT=127.0.0.1:7860` **before** using Start. For a prebuilt image use the Compose instructions above.

## Source checkout

From the 2.2.0 source tree, prepare `.env` as above. To build locally with an explicit version and use that image, run

```sh
docker compose build --build-arg APP_VERSION=2.2.0 weighthouse
docker compose up -d --no-build
```

See [development](../docs/development.md) to run the backend and frontend directly.
