# workflow_dashboard: Orchestration overview dashboard (runs, failures, held DAGs, cost per workflow)

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | haiku |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [jobs_api](jobs_api.md), [dags](dags.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Visual workflow workbench

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/workflow_dashboard/`
- `ui/src/features/workflow_dashboard/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

GET /summary?window=24h: run counts by state per hour (jobs_runs_v, dags_runs_v); p50/p95 duration per job; top failing jobs; held nodes with reasons
(dags_node_runs_v); schedule misses (schedules_fires_v skipped, when present); per-workflow cpu_s, physical_input_bytes, written_bytes and cost summed from
query_events where client_tags contains 'run:<id>' (+ cost_model_query_v when present).
UI section Workflows path 'workflows' order 0: stacked bars, failing jobs, held workflows with links, CPU per workflow; 15s refresh.
## Acceptance
- [ ] Counts match seeded runs; cost/CPU join by run tag; empty state renders.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
