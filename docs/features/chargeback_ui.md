# chargeback_ui: Chargeback UI: month report, budgets, drill-down, CSV and snapshots

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | S / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | none |
| Sections | Insights |

**Wishlist asks fulfilled:** Chargeback by team or group

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/chargeback/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

UI only (section Insights, path 'insights/chargeback') against chargeback_api. Month picker; team table with budget bars and
an always-visible 'Unallocated capacity' row; drill team -> users -> queries; CSV and Snapshot buttons; links to admin/teams
and unmapped users. Acceptance: mocked-API vitest of report + drill; typecheck passes.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
