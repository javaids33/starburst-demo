# bundle_import_ui: Promotion import UI: dropzone, plan table, secrets form, apply log, push

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | haiku |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [bundle_export](bundle_export.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Admin |

**Wishlist asks fulfilled:** Environment promotion

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/bundle_import/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

UI only (path 'admin/promotion/import', parent bundle_export), coded against the bundle_import_api contract (same wave): dropzone; plan table with colored actions and SQL preview per item; secrets form for
blocked items (password inputs); checkboxes + Apply; results log; Push-to-env dropdown (environments list).
Acceptance: mocked-API vitest incl. blocked-item flow; typecheck passes.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
