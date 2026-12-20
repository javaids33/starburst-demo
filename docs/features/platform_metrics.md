# platform_metrics: one operations dashboard for the platform engineer

| Field | Value |
| --- | --- |
| Wave | 9 (shared-catalog demo) |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | api_core, api_events (hard). Optional: [cluster_overview](cluster_overview.md), [dataset_heat](dataset_heat.md), [lineage](lineage.md), [teams](teams.md), [workflow_rbac](workflow_rbac.md), [resource_groups](resource_groups.md), [cost_model](cost_model.md), [query_editor](query_editor.md), [jobs](jobs.md), [dags](dags.md), [gov_inventory](gov_inventory.md), [iceberg_maintenance](iceberg_maintenance.md) |
| Depended on by | none |
| Sections | Observability (nested under `obs_dashboard`, path `observability/platform-metrics`) |

**Persona:** one platform engineer runs a single Trino/Starburst instance with a shared catalog of 1000+ ETL'd tables, dbt models, managed MVs and federated
tables, read by many teams through many tools. They need one page that says whether the cluster is healthy, who is using it and how, what changed in access,
and where the platform's own jobs spend their time.

**Owns paths** (edit nothing else; one minimal additive edit is listed under "Seed hook"):

- `api/console_api/features/platform_metrics/`
- `ui/src/features/platform_metrics/`
- `api/tests_acceptance/test_s9_platform_metrics.py`

Follows the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task).

## Data flow

1. **Rollup (worker, 30 s).** Two watermark consumers (`core.watermark`, internal rows excluded for the first, only internal rows kept by the second):
   - `platform_metrics` folds completed, non-internal `query_events` into hourly tables, additively and inside one transaction (a failed store rolls back, so a retry cannot double count):
     `platform_metrics_hourly` (hour x user x tool x driver x driver version x resource group: queries, finished, failed, cancelled, user/system errors, denied, cpu, wall, queued, analysis, planning,
     execution, scan bytes/rows, output rows, written bytes/rows, spill events, peak memory), `_errors`, `_hist` (log-bucket histograms of queue wait, planning and execution so **percentiles survive rollup**),
     `_groups` (per Trino group), `_tables` (reads and writes per table and user), `_fingerprints` (per day, with sample SQL, users, tools, tables), `_denials`, `_memory` (queries over 256 MB or that spilled).
   - `platform_metrics_internal` counts console-owned (internal) queries per hour and feature (the `feature:<id>` client tag), for the crawl and sampler volume.
2. **Capacity (same tick).** `cluster_overview_samples` (15 s samples, 7 day retention) are folded into `platform_metrics_capacity` by hour (incremental: the hours since the last run are recomputed; node joins and
   leaves are the positive and negative deltas of `active_nodes` between consecutive samples). Resource-group running and queued counts are sampled from `system.runtime.queries` into `platform_metrics_rg`.
   `cost_model_query` is folded into `platform_metrics_cost` per resource group and hour (last 72 h each pass, everything on `POST /refresh`).
3. **Audit trail (same tick).** `workflow_rbac` and `teams` keep no history, so the worker snapshots `workflow_rbac_grants`, `teams_members` and `teams_mappings` and writes what changed to
   `platform_metrics_audit` (add / change / remove). The first snapshot of each kind is a silent baseline. Read-only on their tables; nothing in those features changes. A change is dated when it is noticed (within one tick).
4. **API denials.** The core request middleware (`core/reqlog.py`) writes every refused request to the core table `core_access_events` (user, method, path, status, request id, time): 401, 403 (`require_admin`, team authz) and the 422 of the workflow_rbac write guard (recognised by its body, so plain validation errors are not denials). It also keeps the successful writes (POST/PUT/PATCH/DELETE, 2xx) of a user denied in the last hour, so a retry can be told from a first attempt; nothing else is recorded. The worker folds denials by id watermark into `platform_metrics_api` (hour, status, user), so they survive restarts. RBAC-filtered list endpoints return 200 and leave no record.
5. **Read model.** Every page reads the rollups only (no scan of `query_events`), except the denied-then-retried lookup, which joins the few denial rows to `query_events` by index.
   Rollups outlive `query_events` retention (kept 400 days). A metric that fails reports `error` and does not take its tab down.

Teams are resolved through the `teams` feature's own rules (`resolve`), falling back to `teams_user_team`, then `Unassigned`.

## Seeded history (simulated, never live)

Live samples only start when the stack starts and the laptop runs one node. `capacity.backfill(ctx, days=30, seed=7)` writes **30 days of simulated hourly capacity**, consistent with the seeded query history:
the hourly demand index comes from the real `query_events` per hour (a diurnal profile when there is no history), scaled to a production-like fleet of 3 workers x 5 slots. It includes
2 autoscale-lag episodes (queue forms for 2 and 3 hours while workers stay at 3, then 3 to 6 and 3 to 5 workers) and 2 node-churn episodes (a worker flaps; a worker is replaced by two), and resource-group
saturation against the real `trino_rg` limits. It also writes a small sample audit trail (9 grant, member and mapping changes).

- Every simulated row carries `simulated = true` (`platform_metrics_capacity`, `_rg`, `_audit`). A live hour always replaces a simulated hour; a simulated write never overwrites a live hour (`ON CONFLICT ... WHERE simulated`). Re-running replaces earlier simulated rows. `DELETE /capacity/backfill` removes them all.
- The API returns `seeded`, `seeded_hours`, `live_hours` and a `note` on every metric that touches them, and `simulated` on each point. The UI shows a **seeded history** badge on those charts, draws seeded points **dashed**, and shows a page banner with the hour counts. Nothing simulated is drawn like live data.
- Admin endpoint `POST /api/v1/platform_metrics/capacity/backfill` calls it; `scripts/seed/shared_catalog.py` calls that endpoint (after `POST /refresh`) at the end of the seed, unless `--skip-capacity`.

## Metrics

Each is served with `id`, `title`, one-sentence `definition` and `source` (the UI prints definition above and source below every panel; the same strings are in `GET /catalog`).

### Query plane (`GET /query-plane?days=&dim=user|team|group`)

| Metric id | Shows | Source |
| --- | --- | --- |
| `failure_rate` | failed / (queries - cancelled) per period (line), user vs system errors, top error codes (bars) | hourly, errors |
| `queue_wait` | p50 / p95 / p99 queue wait per period (lines), accurate to a log bucket | hist |
| `plan_vs_exec` | mean queued, analysis+planning and execution seconds per query (stacked bars), planning share | hourly |
| `cost_by_dim` | CPU hours, scanned bytes and CPU share by user, team or Trino group (table) | hourly, groups, teams |
| `scan_efficiency` | bytes scanned per row returned and rows scanned per row returned, per user (table) | hourly |
| `write_footprint` | bytes and rows written by table and by team (tables) | tables |
| `table_heat` | rating counts and bytes, biggest dormant tables, via the `dataset_heat` service (`available: false` without it) | dataset_heat |
| `view_usage` | reads and users per view, the base tables behind it, and reads reaching each base table through views | lineage edges + tables |
| `repeated_queries` | same-fingerprint queries run >= N times, ranked by CPU a cache or MV would save, with a recommendation (`materialized view`: >= 20 runs and (avg CPU >= 5 s or avg scan >= 64 MB); `result cache`: >= 10 runs and (>= 2 users or >= 50 runs); else `watch`) | fingerprints |
| `client_adoption` | queries and users per normalised tool (tableau, superset, trino-cli, ... ; every `console-<feature>` folds into `trino-console`), driver and version from the user agent (`trino-jdbc 468`, `trino-python-client 0.341`), tool trend | hourly |
| `memory_pressure` | daily largest query peak vs cluster heap, spill events and bytes, top memory queries | hourly, memory, capacity |

### Capacity plane (`GET /capacity?days=`)

| Metric id | Shows | Source |
| --- | --- | --- |
| `cpu_utilisation` | mean and peak `processCpuLoad` per hour or day, hours above 80% | capacity |
| `node_churn` | workers min/max per period, joins and leaves (bars), event list | capacity |
| `heap_headroom` | peak heap used share and headroom, largest single-query peak as a share of heap | capacity + hourly |
| `autoscale_lag` | runs of consecutive hours with a mean queue >= 1 during which node count did not grow; reports peak queue, workers at start and peak, hours until the first node joined (`never scaled` if none); a queue that grew nodes in its first hour is not an episode | capacity |
| `rg_saturation` | peak running vs `hard_concurrency_limit`, peak queued vs `max_queued`, hours at limit, hours queueing, per group; saturation series | rg + `trino_rg.resource_groups` |
| `concurrency_heatmap` | mean running queries, weekday x hour (7 x 24) | capacity |

### Governance and platform (`GET /governance?days=`)

| Metric id | Shows | Source |
| --- | --- | --- |
| `access_denied` | denied queries (`PERMISSION_DENIED` or `Access Denied...`) and API 403 / 401 per period, top users and tables | hourly, api, denials |
| `grant_churn` | grant, member and mapping changes per period, current counts, recent changes with a `seeded` flag | audit |
| `worksheet_usage` | saved and shared queries per owner, editor runs (`source=console-editor`) per user and team | `query_editor_saved`, hourly |
| `job_reliability` | job and DAG success rate per period, retries (`attempt - 1`), mean time to recover (a failed run to the next success of the same job), least reliable jobs | `jobs_runs`, `dags_runs` |
| `platform_jobs` | internal queries per feature (crawls, samplers), Iceberg maintenance runs per action, catalog objects and last crawl, event retention (days, oldest event, count) | internal, `iceberg_maintenance_results`, `gov_inventory_objects` |

### Cross-plane (`GET /cross-plane?days=&retry_minutes=30`)

| Metric id | Shows | Source |
| --- | --- | --- |
| `cost_by_rg_hour` | cost per resource group per hour (stacked bars, top 6 + other) | cost |
| `denied_retries` | each denial, whether the same user ran the same table (any overlap of `tables`) or fingerprint within N minutes, how long it took, and whether a retry then finished | denials + `query_events` |
| `queue_vs_load` | one chart: cluster CPU % (area), queue wait p95 and failed queries (right axis), hourly | hourly, hist, capacity |

Other routes: `GET /catalog`, `GET /status` (rollup coverage, pending events, seeded vs live hours), `POST /refresh` (admin: roll up now), `POST` and `DELETE /capacity/backfill` (admin).
Registry: `service/platform_metrics` (`summary(days)`: queries, failed, denied).

## UI (`/observability/platform-metrics`; `?tab=query|capacity|governance|cross`, `?days=1|7|30|90`)

Four tabs, a window selector, and a banner when the capacity history includes seeded hours. Every metric is a panel: title, one-line definition, chart or table, `Source: ...`.
Charts are `recharts` with theme variables only; seeded points are dashed and the panel carries a "seeded history" badge. The cost panel has a user / team / group switch, the denied-retry panel a retry-window selector.

## Known limits

- Percentiles come from log buckets (1 ms to 1 h), so a value is exact to its bucket, not to the millisecond.
- Node churn counts changes of the active-node count between 15 s samples; a node that leaves and returns within one sample is invisible. CPU is the coordinator JVM's `processCpuLoad` (`/v1/status`).
- Resource-group samples are taken every 30 s; a burst shorter than that can be missed. Live resource-group rows only exist from when the worker started.
- API denials come from `core_access_events` (written by the request middleware, one insert per refused request); a failed insert never affects the response.
- The audit trail dates a change when the worker notices it, not when it was made, and has no actor (the owning tables do not record one).
- `cost_by_rg_hour` follows `cost_model` (which prices per query from its own rates); queries without a resource group count under `unassigned`.
- Event retention runs are not recorded anywhere by core; the panel shows the retention policy, oldest event and count instead of run history.
- `table_heat` rebuilds the `dataset_heat` read model per request (about a second at 1000+ objects); everything else is a rollup read.
- The seeded event history has flat queue waits, one user agent and no denials, so those panels are most useful on real traffic; the acceptance test posts real events to exercise them.

## Acceptance

- [x] Unit tests (`tests/test_unit.py`, `tests/test_planes.py`: every metric's shaping and SQL wiring, simulation determinism, episode detection, audit diff, API log, worker, HTTP and admin gates) and a real-Postgres test (`tests/test_pg.py`, `CONSOLE_TEST_DATABASE_URL`: every metric's SQL, replay safety, fold of cluster samples, backfill never overwriting live hours, denied-then-retried).
- [x] UI: vitest for the model helpers (seeded split, formatters), every query-plane panel showing definition and source, seeded labelling (and not claiming it when absent), per-metric error isolation, tab and window wiring.
- [ ] Live: `api/tests_acceptance/test_s9_platform_metrics.py` (after rebuild + seed): 25 metrics each with definition and source, exact per-user numbers for a posted workload (counts, cpu, repeated fingerprint with recommendation, bytes per returned row, driver version, error code, write footprint), team and group cost, catalog-scale heat and view usage, seeded capacity history flagged and live hours untouched, autoscale and churn episodes found, admin-only backfill that is idempotent, grant add/remove in the audit trail, API 403 counted, denied-then-retried found with the right window, planes load fast.

## Definition of done

- [x] `ruff check`, `npm run typecheck && npm run lint && npm test && npm run build` clean for owned paths.
- [ ] Integrator: rebuild api + ui, run `scripts/seed/shared_catalog.py` (it calls the backfill) or `POST /api/v1/platform_metrics/capacity/backfill`, run the acceptance file.

## Seed hook (the one edit outside owned paths)

`scripts/seed/shared_catalog.py`: a `backfill_capacity(api, log)` helper and one call at the end of `main()` (flag `--skip-capacity`). It posts `/refresh` then `/capacity/backfill`, tolerating a missing feature (404).

## Test data and rebuilding

Acceptance tests create users and objects with the prefixes `accept_`, `acc_` / `acc5_` (`acc<digits>_`), `pm_`, `test_` and `scratch_` (hyphen or underscore), and send events with an `accept...` source. `testdata.py` holds the rules. The live rollups count test traffic like any other, because the acceptance suite asserts on its own numbers. Test data leaves the metrics through `scripts/seed/cleanup_test_data.py --apply`: it marks test queries internal (a test user, an `accept...` source, or any test table), deletes test users' access events, worksheets, jobs, DAGs, grants and teams, and then calls the recompute below. Internal-load accounting also skips test queries that cleanup marked internal.

`POST /api/v1/platform_metrics/recompute` (admin) rebuilds every event-derived rollup from scratch: it clears the rollups for the span `query_events` still holds, resets the watermarks, re-reads every event (and `core_access_events`) and re-derives cost. Rollup rows older than event retention cannot be replayed, so test users' and test objects' rows are deleted from them by name. The audit trail takes a snapshot first, so the test grants and members the cleanup removed are recorded and then purged with the other test changes. `scripts/seed/cleanup_test_data.py --apply` calls it at the end (`--skip-recompute` to leave it out).

## Demo denials

`scripts/seed/demo_denials.py` (run by `scripts/tc.sh seed --demo` after `demo_teams.py`) makes seeded non-admin users really attempt admin-only or out-of-grant actions through the API: five are refused by the write guard and retry (three with their own team's schema, two after an admin adds the grant), one calls another team's job endpoint (403) and retries for its own team, six admin-only calls are refused and never retried, and one user is refused twice. It is idempotent (jobs named `denial_demo_*` mark what was done).

