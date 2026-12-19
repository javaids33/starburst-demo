# catalogs_admin_ui: Catalog admin UI: list with drift, connector wizard, edit, versions, rollback

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | repl_ui |
| Sections | Admin |

**Wishlist asks fulfilled:** Live config rollout with automatic rollback

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/catalogs_admin/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

UI only (section Admin, path 'admin/catalogs/*') against catalogs_admin_api. Table with managed/drift badges; wizard
(connector -> dynamic form from /connectors -> Test -> Create); edit drawer warning 'edit = drop + create (brief outage)' and
'credentials are stored in plaintext in the Trino catalog store'; version SqlDiff-style JSON diff + Rollback; delete with typed name.
Route 'admin/catalogs/new?connector=' is linked by repl_ui. Acceptance: mocked-API vitest wizard + rollback; typecheck passes.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
