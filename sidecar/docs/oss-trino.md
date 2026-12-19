# Running Starkey against public Trino (OSS, tested on 484)

Verified by the `pod_trino_spike` task against `trinodb/trino:484` (dev stack, no auth). What pod_* tasks must assume:

## What changed vs the Starburst design

| Topic | Starburst design | OSS Trino 484 reality | What Starkey does |
| --- | --- | --- | --- |
| DuckDB `ATTACH '' AS starburst (TYPE TRINO)` | assumed to exist | **No such DuckDB extension exists** (core or community, 404) | `StarburstSource` speaks the Trino HTTP protocol itself (httpx, `POST /v1/statement` + `nextUri`); no new deps |
| How federated plans execute | DuckDB reads `starburst.*` catalog | n/a | `StarburstSource.connect()` wraps `DuckDBEngine.execute`: label `trino_federated` runs on Trino and returns an object with `fetch_arrow_table()/fetchall()`; every other label runs in DuckDB unchanged |
| Hybrid plans (`Engine.HYBRID`, owned + unowned tables in one query) | DuckDB joins local + attached Trino tables | cannot work (no attached catalog) | still routed to DuckDB and will fail on the Trino tables. **Pods must not rely on HYBRID**; materialise the Trino side first (`/*+ ENGINE(starburst) */ SELECT ...` then load) |
| Auth | JWT / LDAP / OAuth | dev stack has no auth; Trino ignores `Authorization` unless an authenticator is configured | `Authorization: Bearer` is sent only when `STARKEY_STARBURST_AUTH_MODE=jwt` and a token file exists; refreshed in place by `refresh_jwt` |
| Identity | principal from JWT | `X-Trino-User` is the user | `X-Trino-User` = `STARKEY_STARBURST_USER` (default `starkey`) |
| Telemetry | | HTTP event listener -> `query_events` | `X-Trino-Source: starkey`, `X-Trino-Client-Tags: starkey,<STARKEY_TENANT_ID>`; rows appear with `source='starkey'`, `client_tags={starkey,<tenant>}` |

## Headers sent (every request, including nextUri follow-ups)

`X-Trino-User`, `X-Trino-Source: starkey`, `X-Trino-Client-Tags: starkey,<tenant>`, `X-Trino-Catalog` (`STARKEY_STARBURST_CATALOG`), `X-Trino-Schema` (`STARKEY_STARBURST_SCHEMA`), `X-Trino-Time-Zone: UTC`, optional `X-Trino-Session` from env `STARKEY_STARBURST_SESSION="k=v,k2=v2"` (e.g. `query_max_run_time=10m`; unknown session properties are rejected by Trino, so only set real OSS ones), optional `Authorization`.

## Protocol differences handled

- **Trailing `;`** is rejected by Trino: stripped before POST.
- **Paging**: the POST returns no rows; the client follows `nextUri` (queued -> executing) until it is absent, accumulating `data`. A 60,000-row `tpch.sf1.orders` read returned all rows across multiple pages. The result is fully materialised (then Arrow); there is no streaming to the caller yet.
- **nextUri host**: rebased to the host the client dialled, so it works behind a router/LB that advertises another address.
- **Retries**: 502/503/504/429 and transport errors are retried with backoff (6 attempts). Query errors (`error` in the payload) raise `TrinoQueryError(query_id, error_name)`.
- **Cancel**: on error/timeout (`STARKEY_STARBURST_QUERY_TIMEOUT`) or row-cap truncation, `DELETE nextUri` is sent.
- **Types to Arrow**: bigint/integer/smallint/tinyint -> int64, double/real -> float64, boolean -> bool, decimal(p<=38,s) -> decimal128, **everything else (varchar, date, timestamp, array, map, row, varbinary, uuid, json) arrives as text and stays string**. Cast in SQL if a consumer needs native temporal types.
- The `/*+ ENGINE(starburst) */` hint is stripped from the SQL sent to Trino (`QueryRouter` sets `plan.local_sql` to the clean statement; the engine wrapper strips it again for callers that pass the raw SQL).

## Routing paths verified live (iceberg.demo.t, 25 rows)

- Path B: `/*+ ENGINE(starburst) */ SELECT count(*) ...` -> engine `trino_federated`, reason `explicit_hint`, `[[25]]`.
- Path D: `SELECT regionkey, count(*) ... GROUP BY regionkey` -> `trino_federated`, reason `heavy_compute`, 5 rows of 5.
- Unowned-only table refs -> `trino_federated`, reason `cross_team_ref` (60k-row result paged correctly).
- Note `QueryRouter` treats a table with no schema/catalog as owned; fully qualify Trino tables. Set `STARKEY_OWNED_NAMESPACES` to the pod's own schemas only.

## Known issues outside this task's owned files (report to the sidecar owner)

1. ~~DuckDB 2.x removed `fetch_arrow_table()`~~ **Fixed**: every DuckDB result goes through `starkey.engine.arrow_compat.fetch_arrow` (`to_arrow_table` on DuckDB >= 1.4/2.x, `fetch_arrow_table` on older 1.x), so local DuckDB queries (path A) work again.
2. ~~`Dockerfile` did not build~~ **Fixed**: `README.md` is copied next to `pyproject.toml`, and the extension pre-install is a heredoc run as the `starkey` user (extensions land in the runtime user's `~/.duckdb`). `docker build -t starkey:local .` works from the repo root.
3. `/readyz` reports not_ready while `s3` has no buckets configured; Trino side is healthy.

## Running the spike by hand

```bash
docker build -t starkey-spike:local sidecar
docker run -d --name starkey-spike --network trino-console_default -p 18765:8765 \
  -e STARKEY_MODE=dev -e STARKEY_TENANT_ID=acme -e STARKEY_STARBURST_HOST=trino -e STARKEY_STARBURST_PORT=8080 \
  -e STARKEY_STARBURST_TLS_ENABLED=false -e STARKEY_STARBURST_CATALOG=iceberg -e STARKEY_STARBURST_SCHEMA=demo \
  -e STARKEY_HMS_ENABLED=false -e STARKEY_ICEBERG_ENABLED=false -e STARKEY_KAFKA_ENABLED=false -e STARKEY_OWNED_NAMESPACES=mine \
  starkey-spike:local
curl -s -X POST localhost:18765/query -H 'content-type: application/json' \
  -d '{"sql":"/*+ ENGINE(starburst) */ SELECT count(*) AS n FROM iceberg.demo.t"}'
```

Integration tests: `cd sidecar && python -m pytest tests/test_trino_live.py -m integration` (needs Trino at `STARKEY_TEST_TRINO_URL`, default `http://localhost:8080`).

## Read-only pod against the Trino Console stack (verified)

Loads `iceberg.demo.t` through the Iceberg REST catalog with MinIO's read-only `sidecar` user, serves it from DuckDB, and registers with the console:

```bash
docker build -t starkey:local .
docker run -d --name starkey-local --network trino-console_default -p 18765:8765 \
  -e STARKEY_MODE=dev -e STARKEY_TENANT_ID=acme -e STARKEY_POD_NAME=starkey-local -e STARKEY_POD_ENDPOINT=http://starkey-local:8765 \
  -e STARKEY_STARBURST_HOST=trino -e STARKEY_STARBURST_PORT=8080 -e STARKEY_STARBURST_TLS_ENABLED=false \
  -e STARKEY_STARBURST_CATALOG=iceberg -e STARKEY_STARBURST_SCHEMA=demo -e STARKEY_HMS_ENABLED=false -e STARKEY_KAFKA_ENABLED=false \
  -e STARKEY_ICEBERG_CATALOG_TYPE=rest -e STARKEY_ICEBERG_CATALOG_URI=http://iceberg-rest:8181 -e STARKEY_ICEBERG_WAREHOUSE=s3://warehouse/ \
  -e STARKEY_ICEBERG_COMPACTION_ENABLED=false -e STARKEY_ICEBERG_SNAPSHOT_EXPIRY_ENABLED=false \
  -e STARKEY_ICEBERG_ORPHAN_CLEANUP_ENABLED=false -e STARKEY_ICEBERG_MANIFEST_REWRITE_ENABLED=false \
  -e STARKEY_S3_ENDPOINT_URL=http://minio:9000 -e STARKEY_S3_PATH_STYLE=true \
  -e AWS_ACCESS_KEY_ID=sidecar -e AWS_SECRET_ACCESS_KEY=sidecar-readonly -e AWS_REGION=us-east-1 \
  -e 'STARKEY_POLICY_TABLES=[{"schema":"demo","table":"t"}]' -e STARKEY_POLICY_VERSION=local-v1 \
  -e STARKEY_CONSOLE_URL=http://api:8700 starkey:local
curl -s -X POST localhost:18765/query -H 'content-type: application/json' -d '{"sql":"SELECT count(*) AS n FROM t"}'   # [[25]], engine duckdb
curl -s localhost:8700/api/v1/pod_registry   # starkey-local, status online, table_count 1
```

At startup the pod loads every `STARKEY_POLICY_TABLES` entry (or, when none are set and `STARKEY_CONSOLE_URL` is, the console's compiled policies) with `select`/`filter` applied before the data enters DuckDB, and heartbeats the served tables (snapshot id, rows, policy_version) to the console.
