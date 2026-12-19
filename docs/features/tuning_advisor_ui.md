# tuning_advisor_ui: Tuning advisor UI: findings, evidence, copy/apply

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | [tuning_advisor](tuning_advisor.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Insights |

**Wishlist asks fulfilled:** Config tuning suggestions

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/tuning_advisor/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

UI only (section Insights, path 'insights/tuning'): findings list with severity chips and status filter, evidence drawer with query links,
Copy SQL, Dismiss, Apply (admin; 400 shows the SQL to copy). Acceptance: mocked-API vitest; typecheck passes.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
