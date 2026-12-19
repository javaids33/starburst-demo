# workload_impact: Dashboard and prod-app impact incidents and status board

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | [workload_classifier](workload_classifier.md), [incidents](incidents.md) |
| Depended on by | none |
| Sections | Observability |

**Wishlist asks fulfilled:** Workload type breakdown

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/workload_impact/`
- `ui/src/features/workload_impact/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Logic
Worker 60s: failed non-internal query_events joined to workload_classifier_v (dashboard | prod_app), grouped by (app_name, error_code) in 15-min
windows (workload_impact_windows(app_name, error_code, window_start, failures, users text[], tables text[])). >= 2 failures, or any prod_app failure ->
incidents.open(kind='workload_impact', title '<app> failing: <error>', detail {failure_count, affected_users, tables, sample_query_id}, dedup 'wi:<app>:<error>').
Auto-resolve after 30 min without failures or a success of the same fingerprint. Slower anomalies on these workloads (anomalies_open, if present) also open.
Ad hoc never opens.
## API / UI
GET /status-board (per app green/amber/red last hour); GET /apps/{app}. UI 'observability/workload-health' status tiles + incident table.
## Acceptance
- [ ] Two dashboard failures same error -> one incident count 2; one prod_app failure opens; success resolves; ad hoc ignored; works without anomalies.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
