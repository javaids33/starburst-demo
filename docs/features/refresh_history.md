# refresh_history: Refresh and scheduled-run history (observability for cron-scheduled MVs and jobs)

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [jobs_api](jobs_api.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Observability |

**Wishlist asks fulfilled:** Observability for cron-scheduled MVs

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/refresh_history/`
- `ui/src/features/refresh_history/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API (/api/v1/refresh_history; views only, each source optional, detected via information_schema in schema starkey)
Unified stream from jobs_runs_v, managed_mv_refreshes_v, dags_runs_v and external scheduled queries inferred from query_events with tag 'job:<name>'
but no 'feature:jobs' (Airflow-tagged etc).
GET /runs?target&status&since -> [{kind, name, target_fqn, trigger, status, started_at, ended_at, duration_s, rows_written, error, query_ids}];
GET /jobs -> per name: last status, last success, p50/p95 duration, success rate 7d, consecutive_failures, next_run (schedules_schedules when present).
## UI (section Observability, path 'observability/refreshes')
Jobs table with status dots + duration sparkline; drill to runs; failed-only filter; error text + query links.
## Acceptance
- [ ] consecutive_failures for success, fail, fail = 2; inferred external runs appear; renders with any source missing.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
