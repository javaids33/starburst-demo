# import_sql: Import SQL files/folders as jobs and an inferred DAG

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [jobs_api](jobs_api.md), [dags](dags.md), [sql_lint](sql_lint.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Better import

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/import_sql/`
- `ui/src/features/import_sql/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API (/api/v1/import_sql)
POST /preview (zip upload or JSON [{path, sql}]): split with sqlglot (trino); writes from CTAS/INSERT/MERGE targets, reads from table refs
(qualified with an optional default catalog/schema); one job per file; edge A -> B when B reads what A writes; '-- depends_on: a.sql' header adds edges;
inferred cycles -> warning + edge dropped; unparseable statements imported verbatim with a warning. -> {batch_id, jobs:[{name, statements}], edges, warnings}.
POST /apply {batch_id, renames} -> jobs + DAG via services; reapply 409. Table import_sql_batches(id, source_name, proposal jsonb, applied, created_at).
## UI (section Workflows, path 'workflows/import/sql', parent workflow_ui)
Wizard: upload, DagView preview, rename, apply.
## Acceptance
- [ ] a.sql (CTAS x) + b.sql (reads x) -> edge a -> b; header edge; cycle warning; 409 on reapply; fixture tests.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
