# cluster_overview: Cluster overview: version, nodes, live queries with kill, sampled history

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | haiku |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | metrics_export, resource_groups |
| Sections | Admin |

**Wishlist asks fulfilled:** Built-in dashboards; Starburst/Galaxy-style web console

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/cluster_overview/`
- `ui/src/features/cluster_overview/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
cluster_overview_samples(ts timestamptz pk, active_nodes int, running int, queued int, blocked int, failed_1m bigint,
finished_1m bigint, heap_used_bytes bigint, heap_max_bytes bigint, cpu_load double precision, up bool). Retention 7 days.

## Worker (15s) -- exact sources (verified on 484)
- rest_get('/v1/info') (version, uptime, starting) and rest_get('/v1/status') (heapUsed, heapAvailable, processCpuLoad, processors).
- `SELECT state, count(*) FROM system.runtime.queries GROUP BY 1` (running/queued/blocked).
- `SELECT "failedqueries.oneminute.count", "completedqueries.oneminute.count" FROM jmx.current."trino.execution:name=querymanager"` (never count(*) on jmx).
- active_nodes = count(*) FROM system.runtime.nodes WHERE state='active' (/v1/node is 404).
- On any failure insert up=false, active_nodes=0.
Service 'cluster_overview': latest_sample().

## API (/api/v1/cluster_overview)
GET /summary {version, uptime, environment, coordinator, active_nodes, running, queued, heap_used_bytes, heap_max_bytes, nodes:[...]};
GET /history?minutes=60; GET /queries/live (system.runtime.queries in RUNNING|QUEUED|PLANNING|STARTING|FINISHING);
POST /queries/{id}/kill (require_admin; id ^[A-Za-z0-9_]+$; CALL system.runtime.kill_query(query_id=>..., message=>'killed from Trino Console')).

## UI (section Admin, path 'cluster')
Stat tiles; running/queued + heap charts (15m/1h/6h/24h); nodes table; live queries (5s refresh, kill confirm, link
/insights/queries/:id); 'Open in Trino UI' link.

## Acceptance
- [ ] summary version 484; ~20 samples in 5 min; a long query appears live and can be killed; bad id 400; retention unit-tested.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
