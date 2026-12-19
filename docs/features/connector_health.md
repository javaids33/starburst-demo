# connector_health: Per-catalog probes and error-rate monitor

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | M / 3 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | catalog_rollout_api |
| Sections | Observability |

**Wishlist asks fulfilled:** Live config rollout with automatic rollback

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/connector_health/`
- `ui/src/features/connector_health/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
connector_health_probes(catalog, ts, ok, latency_ms, error); connector_health_stats(catalog, bucket_start, queries, failures_external, failures_user,
p95_wall_s, PK(catalog, bucket_start)) per-minute rollup (watermark consumer 'connector_health'; catalogs from query_events.catalogs; internal excluded;
USER_ERROR separate from EXTERNAL/INTERNAL_ERROR). connector_health_optout(catalog pk). Retention 7 days.
## Worker (30s)
Probe SELECT 1 FROM <cat>.information_schema.schemata LIMIT 1 per catalog except system/jmx/opt-out (10s timeout, console-internal).
Service 'connector_health': error_rate(catalog, since, until) -> {queries, external_failures, rate, p95_wall_s}; probe(catalog).
## API / UI
GET /catalogs; GET /catalogs/{name}/series?minutes. UI section Observability 'observability/connectors': card grid + sparklines.
## Acceptance
- [ ] Probe rows per catalog; broken catalog ok=false with error; rollup separates USER_ERROR (fixture); per-minute series.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

## Direct connections and pushdown

Catalogs whose connector (from `system.metadata.catalogs`) is a JDBC type (postgresql, mysql, mariadb, sqlserver, oracle,
redshift, singlestore, clickhouse, snowflake, ...) reach their source database directly. The Connectors page has a
"Direct connections" tab per such catalog:

- **Pulled load**: queries, rows and bytes from `query_events.io_inputs` (`physicalInputRows/Bytes` of inputs whose
  `catalogName` is the catalog), split by team (teams resolution: client tag, mapping, membership) and by client tool
  (query `source`, falling back to the user agent).
- **Heaviest federated queries**: top N distinct query shapes (by fingerprint) ranked by rows pulled, with how often the
  shape ran. Metadata statements (information_schema, SHOW, DESCRIBE) are excluded.
- **Pushdown**: each heavy query is EXPLAINed as source `console-internal` and the plan is read (`direct.analyze_plan`).
  A filter is pushed when the scan's table handle has `constraint on [...]` or a generated `Query[... WHERE ...]`; it is
  residual when a `ScanFilter(filterPredicate)` or a `Filter` node sits above the scan. An aggregation is pushed when the
  handle carries `_pfgnrtd_` columns, residual when an `Aggregate` node is above the scan. Limit/TopN likewise
  (`limit=`). A join above two scans of the same catalog runs in Trino. Verdict per query: `pushed`, `unpushed_filter`,
  `unpushed_aggregation`, `unpushed_join`, `full_scan`, `unavailable`. Results are cached in memory and in
  `connector_health_pushdown` (key sha1(catalog, schema, sql), pruned after 7 days).
- **Protect the source**: plain-language suggestions per catalog (add a predicate on an indexed column, materialize into
  Iceberg, pre-aggregate in a source view, resource-group cap for a dominant team or tool).

API: `GET /api/v1/connector_health/direct?minutes=1440&top=5&explain=true` and `GET /direct/{catalog}`.
