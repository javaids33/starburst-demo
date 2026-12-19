# obs_dashboard: Built-in observability overview dashboard

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | haiku |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | none |
| Sections | Observability |

**Wishlist asks fulfilled:** Built-in dashboards

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/obs_dashboard/`
- `ui/src/features/obs_dashboard/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API (/api/v1/obs_dashboard)
GET /overview?since=24h -> panels from query_events (internal excluded): queries per hour by state, failure rate,
p50/p95 wall_s, top 10 error_code, top users by cpu_s, top sources, last 10 failed queries. No tables.

## UI (section Observability, path 'observability', order 0)
Range 1h/24h/7d; KPI tiles (queries, failure %, p95, active users, running now from /api/v1/cluster_overview/summary);
recharts grid. Optional panels shown only when useFeatureInstalled(<id>): cluster_overview history, storage_growth top,
freshness stale count, incidents open, refresh_history jobs, cost_model summary, workload_classifier breakdown, schedules next fires.
Tiles link to detail pages; 30s auto-refresh.

## Acceptance
- [ ] Renders with only query_events; a missing feature hides its panel with no console errors; range applies everywhere; failures link to detail.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
