# Use PostgreSQL

SQLite is the default. To use a separate PostgreSQL server, set `DATABASE_URL` in `.env` to the connection URL for your installation. Protect the connection and credential according to your database policy.

```dotenv
DATABASE_URL=postgresql://weighthouse:password@database-host:5432/weighthouse
```

Tables are created and upgraded at startup. Changing `DATABASE_URL` selects a different database. It doesn't copy users, ownership, or other records from SQLite. Plan a separate migration if you need to keep those records.

An optional overlay runs PostgreSQL 17 beside Weighthouse. For a fresh installation, set a long URL-safe password in `.env`.

```dotenv
POSTGRES_PASSWORD=replace-with-a-long-random-password
```

Use the same two Compose files for subsequent operations.

```sh
docker compose -f docker-compose.yml -f docker-compose.postgres.yml up -d
```

The overlay stores PostgreSQL data in the `weighthouse-postgres-data` volume. The application waits for the database health check. Back up the database separately from `data` using your normal PostgreSQL tools. Verify that you can restore it.

## Coming from 1.3.x on the overlay

The project name changed. A 1.3.x installation may have a volume named `modelharbor_postgres-data`. Check with `docker volume ls` and record the exact volume, PostgreSQL major version and database credentials. A plain external `DATABASE_URL` is unaffected.

Take a tested backup and stop the original stack using its original directory, project name, and Compose files. Keep the old volume. The example below copies a **stopped PostgreSQL 17** data directory into a **new, empty** volume. For a different major version, use a supported [PostgreSQL upgrade method](https://www.postgresql.org/docs/17/upgrading.html) instead.

```sh
docker volume inspect modelharbor_postgres-data
docker volume ls
```

Confirm the old name exists and that `weighthouse-postgres-data` doesn't already contain a database. Substitute your actual old volume if needed. Keep the original username, password, and database name in `.env`. Don't proceed on a failed inspection.

```sh
docker volume create weighthouse-postgres-data
docker run --rm \
  -v modelharbor_postgres-data:/from:ro \
  -v weighthouse-postgres-data:/dst \
  alpine sh -ec 'test "$(cat /from/PG_VERSION)" = 17 && test -z "$(ls -A /dst)" && cp -a /from/. /dst/'
```

Check the exit status before starting the two services with the command above. Sign in with an existing account and verify your library before retiring the old volume.
