# query_history: Query history list, failure explorer and summary API

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | haiku |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | none |
| Sections | Insights |

**Wishlist asks fulfilled:** Built-in dashboards; Per-user workload profile

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/query_history/`
- `ui/src/features/query_history/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API (/api/v1/query_history; reads query_events, excludes internal unless ?internal=true)
- GET /summary?since=24h -> {counts_by_state, by_source, by_user, top_slowest[10], top_errors[{error_code, count, sample_query_id}]}
- GET /similar/{query_id} -> earlier runs with the same fingerprint [{query_id, end_time, wall_s, state}]
- GET /errors/top?since

## UI (section Insights, path 'insights/queries')
FilterBar (range 1h/24h/7d/30d; user, source, state, query_type, tag, table, text; URL-synced). Server-paged DataTable
over GET /api/v1/query_events; row click -> /insights/queries/:id (query_detail). Failures sub-view: top errors with samples.

## Acceptance
- [ ] newest 50 first + paging; state=FAILED and text 'nation' filter; similar ignores literals; < 1s on 100k rows.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.


## S9 update: platform traffic excluded by default

`summary` and `errors/top` take `exclude_platform` (default true). It drops rows whose source starts with `console-`,
user `console`/`seed`, or users `accept_*` (shared `PLATFORM_EXCLUDE_SQL` in core/events.py, also accepted by
`GET /api/v1/query_events?exclude_platform=true`, default false there). The UI has an "Include platform traffic" toggle
(URL param `platform=1`). Acceptance: api/tests_acceptance/test_s9_query_history.py.
