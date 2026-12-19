# workflow_ui: Visual workflow workbench: DAG canvas editor and live run view

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | [dags](dags.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | workflow_history_ui |
| Sections | Workflows |

**Wishlist asks fulfilled:** Visual workflow workbench; Ordered dependencies (a DAG) for SQL jobs

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/workflow_ui/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

UI only, section Workflows, path 'workflows/dags/*'.
- /workflows/dags: list with last run state, schedule (schedules list_for_target via /api/v1/schedules/schedules?target_type=dag), generated badge.
- /workflows/dags/:id editor: job palette (/api/v1/jobs/jobs), drag nodes onto DagView (editable), connect edges, inspector (trigger_rule,
  hold_until_fresh), client-side cycle block with message, Save = PUT new version, version drawer, generated DAGs read-only,
  `getFeaturePanels('workflow.history')` tab (workflow_history_ui plugs in).
- /workflows/dags/:id/runs/:runId: read-only DagView colored by node state, 2s poll; node click shows statements, error, query links, hold_reason;
  banner 'waiting on: A, B'; Run, Retry failed, Cancel; Gantt tab; `getFeaturePanels('dag.run')`; 'Suggested dependencies' panel when
  useFeatureInstalled('dag_edge_inference').
## Acceptance
- [ ] Drag/connect/save creates a version; cycle blocked; run view shows hold reason; retry updates within 5s; strict TS no any; vitest mocked API.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
