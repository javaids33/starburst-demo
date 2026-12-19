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
