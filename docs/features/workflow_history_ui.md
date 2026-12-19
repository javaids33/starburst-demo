# workflow_history_ui: Workflow history UI: Iceberg-backed version timeline, diff, restore

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | [workflow_state_iceberg](workflow_state_iceberg.md), [workflow_ui](workflow_ui.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Workflow state that lives with the data, not on one cluster

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/workflow_history_ui/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

UI only. registerFeaturePanel('workflow.history') (rendered by workflow_ui) and page 'workflows/history': version timeline with cluster badge,
SqlDiff/JSON diff between versions, 'View as of' timestamp picker (/history/{id}?as_of=), Restore button.
Acceptance: mocked-API vitest; typecheck passes.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
