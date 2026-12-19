# business_logic: Portable business logic registry (managed views, routines, snippets) as bundle assets

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 3 |
| Low-hanging fruit | no |
| Depends on | [sql_lint](sql_lint.md), [query_editor](query_editor.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Data |

**Wishlist asks fulfilled:** Portable business logic

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/business_logic/`
- `ui/src/features/business_logic/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
business_logic_assets(id, kind ('view'|'routine'|'snippet'), fqname unique, sql, current_version, owner, description, deployed_version, created_at);
business_logic_versions(asset_id, version, sql, author, ts, note).
## API (/api/v1/business_logic)
CRUD /assets (versioned); POST /assets/{id}/validate (sql_lint); POST /assets/{id}/deploy: view -> CREATE OR REPLACE VIEW + COMMENT;
routine -> CREATE OR REPLACE FUNCTION only where docs/trino-verified.md says routines are supported (memory catalog); other catalogs 400.
GET /assets/{id}/dependencies (sql_lint.io). Startup worker redeploys active routines (memory routines vanish on Trino restart).
bundle_provider 'business_logic' (order 60): assets/<fqname>.sql + meta.json.
## UI (section Data, path 'data/logic')
List, MonacoSql with Validate/Deploy, SqlDiff of versions.
## Acceptance
- [ ] Deployed view queryable; invalid SQL errors without side effects; dependencies list iceberg.demo.t; routine outside memory 400; bundle round trip; routines redeployed after restart.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
