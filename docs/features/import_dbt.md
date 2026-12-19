# import_dbt: Import dbt projects from compiled manifest.json

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | [jobs_api](jobs_api.md), [dags](dags.md), [managed_mv_api](managed_mv_api.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Better import

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/import_dbt/`
- `ui/src/features/import_dbt/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API (/api/v1/import_dbt)
POST /preview with target/manifest.json: model/seed/test nodes; edges from depends_on.nodes; SQL from compiled_code (compiled_sql for older schemas);
missing -> 422 'run dbt compile'. Mapping: table -> managed_mv replace; view -> job with CREATE OR REPLACE VIEW; incremental -> managed_mv append_incremental
on unique_key (flagged best effort); ephemeral -> inlined CTE; tests -> check jobs asserting failing rows = 0 (severity error blocks downstream).
Target catalog/schema from node database/schema with an override map. Not a dbt runtime (no Jinja/macros/packages).
POST /apply creates MVs, jobs, DAG. Table import_dbt_batches.
## UI ('workflows/import/dbt', parent workflow_ui)
Wizard with mapping table + DagView preview.
## Acceptance
- [ ] jaffle-shop-style fixture edges == depends_on; uncompiled 422; each materialization maps; failing test fails its node; manifest v10 and v12 fixtures.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
