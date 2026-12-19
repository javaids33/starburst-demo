# catalog_rollout_ui: Catalog rollout UI: wizard, live run timeline, charts, rollback

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | haiku |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [catalog_rollout_api](catalog_rollout_api.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Admin |

**Wishlist asks fulfilled:** Live config rollout with automatic rollback

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/catalog_rollout/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

UI only (section Admin, path 'admin/rollouts'): wizard (catalog, property edit, probes, thresholds); run detail with phase timeline, probe table,
error-rate and p95 TimeSeriesChart with threshold lines, big Rollback and Abort; 3s poll while active.
Acceptance: mocked-API vitest of wizard + run detail; typecheck passes.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
