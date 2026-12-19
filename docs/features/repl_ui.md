# repl_ui: Replication UI: sources, jobs, runs, drift and reconcile

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [repl_jobs](repl_jobs.md), [catalogs_admin_ui](catalogs_admin_ui.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Managed, incremental replication from other warehouses into Iceberg; Self-service workflows

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/repl_ui/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

UI only, section Workflows, path 'workflows/replication'. Tabs: Sources (catalogs_admin catalogs filtered to JDBC connectors; Add source links
/admin/catalogs/new?connector=; Test); Jobs (mode, cron via schedules target 'repl', last run, lag since last_success_at; create wizard: source,
schema/table via FqnPicker, pk and cursor from columns, target, cron preset); Runs (rows, query links, error); Drift and Reconcile tabs only when
useFeatureInstalled('repl_schema_drift'|'repl_reconcile'). Run now, Pause, Resume; 3s refresh while active.
## Acceptance
- [ ] Add source, create incremental job, run from UI (mocked + one manual check at the gate); absent features hide tabs; typecheck/build.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
