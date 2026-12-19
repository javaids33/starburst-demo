# source_dbs: Source databases (Postgres, MySQL) with changing OLTP data for replication/federation demos

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | M / 3 |
| Low-hanging fruit | yes |
| Depends on | [infra_ops](infra_ops.md) |
| Depended on by | repl_jobs, repl_cdc_infra |
| Sections | platform |

**Wishlist asks fulfilled:** Managed, incremental replication from other warehouses into Iceberg

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `deploy/services/source-dbs.yaml`
- `deploy/source-dbs/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

deploy/services/source-dbs.yaml profile 'sources' (paths relative to deploy/): src-postgres postgres:17 port 5434 db shop (wal_level=logical
so repl_cdc can reuse it); src-mysql mysql:8.0 (pinned; mysql_native_password available) port 3307 db shop.
Init SQL in deploy/source-dbs/: customers, orders, order_items with PKs + updated_at; 1000+ rows each. src-gen small Python container:
every 5s inserts N orders, updates a few (bumps updated_at), occasionally deletes; GEN_PAUSE=1 pauses.
Record in your spec doc the exact verified CREATE CATALOG statements (postgresql; mysql with connection-url
'jdbc:mysql://src-mysql:3306?allowPublicKeyRetrieval=true&useSSL=false').
## Acceptance
- [ ] Both DBs healthy and seeded; max(updated_at) advances; catalogs created via Trino query them; join with iceberg works.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

## Findings / implementation notes (source_dbs)

Files: `deploy/services/source-dbs.yaml` (profile `sources`), `deploy/source-dbs/postgres/01-shop.sql`, `deploy/source-dbs/mysql/01-shop.sql`, `deploy/source-dbs/gen/` (gen.py, Dockerfile, requirements.txt, test_gen.py).

- Ports: src-postgres `5434` (postgres:17, `wal_level=logical`, db `shop`, user/pass `console`/`console`); src-mysql `3307` (mysql:8.0, `mysql_native_password`, verified `mysql.user.plugin = mysql_native_password` for `console`).
- Seed: customers 1200, orders 1500 (ids 1..1500), order_items 4500 (3 per order). Every table has a PK and `updated_at` (Postgres trigger, MySQL `ON UPDATE CURRENT_TIMESTAMP`).
- Network: the service file joins the shared `trino-console_default` network as an **external** network named `shared`, so Trino resolves `src-postgres` and `src-mysql` by service name. The default network is not overridden, so merging with `deploy/compose.yaml` does not change the core services.
- src-gen: every 5s writes one transaction per target (postgres, mysql): 5 inserted orders with 1-3 items, 3 updates that bump `updated_at`, and a delete of one generated order every 10 ticks (seed ids never deleted). Pause with `GEN_PAUSE=1` at start, or at runtime with `docker exec <src-gen> touch /tmp/gen.pause` (remove the file to resume). Verified both.

Verified Trino 484 catalog statements (run live; hyphenated property names must be double-quoted in Trino SQL):

```sql
CREATE CATALOG src_pg USING postgresql WITH ("connection-url" = 'jdbc:postgresql://src-postgres:5432/shop', "connection-user" = 'console', "connection-password" = 'console')
CREATE CATALOG src_mysql USING mysql WITH ("connection-url" = 'jdbc:mysql://src-mysql:3306?allowPublicKeyRetrieval=true&useSSL=false', "connection-user" = 'console', "connection-password" = 'console')
```

Verified results: `src_pg.public.orders` 1554 rows and `src_mysql.shop.orders` 1559 rows, with `max(updated_at)` advancing between reads (about 17s apart). A join of `src_pg.public.orders` to an Iceberg table (`iceberg.scratch_source_dbs.cust_region`) grouped by region returned 4 rows. A join of an Iceberg table to `src_mysql.shop.customers` returned 1574 rows. Scratch schema `iceberg.scratch_source_dbs` was dropped afterwards.

Run (project name kept separate from the core stack, so the shared containers are never touched):

```bash
docker compose --project-directory deploy -p trino-console_srcdbs -f deploy/services/source-dbs.yaml --profile sources up -d --build
```

Findings for consumers:
- Deletes do not move the `updated_at` watermark, so a `repl_jobs` incremental read cannot see them. `repl_cdc` (binlog/WAL) is required for delete propagation.
- Trino dynamic catalogs (`src_pg`, `src_mysql`) are persisted in the Trino catalog volume. They fail while the source containers are down, and they can be removed with `DROP CATALOG src_pg` / `DROP CATALOG src_mysql`.
