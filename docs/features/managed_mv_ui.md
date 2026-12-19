# managed_mv_ui: Managed MV UI: list, detail, refresh history, schedule, Save-as-MV editor action

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Coordinated MV refresh; Observability for cron-scheduled MVs

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/managed_mv/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
UI only (section Workflows, path 'workflows/mvs/*'), against the managed_mv_api contract (same wave).
List with freshness badge + stale flag; detail with definition (SqlBlock), refresh history (DataTable + duration sparkline),
schedule form (CronInput -> /api/v1/schedules/schedules target_type 'mv' when schedules installed), Refresh now, and
`getFeaturePanels('mv.detail')` (mv_groups plugs in). registerEditorAction 'Save as MV' (modal: catalog, schema, name, mode).

## Acceptance
- [ ] Create from editor action, refresh, see history (mocked API vitest); 'mv.detail' panel renders; typecheck passes.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
