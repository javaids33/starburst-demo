# code_snippets: Query to code snippets (Python, SQLAlchemy/pandas, JDBC, dbt, curl, sidecar)

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Query |

**Wishlist asks fulfilled:** Query workshop to code

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/code_snippets/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

UI only. generators.ts pure functions gen(sql, {host, port, user, catalog, schema}) -> {filename, code}: python_trino (trino.dbapi,
triple-quoted SQL with escaping), pandas_sqlalchemy (trino://user@host:port/catalog/schema + pd.read_sql), jdbc_java (text block),
dbt (profiles.yml for dbt-trino + models/my_model.sql with config(materialized='table')), curl_rest (POST /v1/statement + nextUri loop),
starkey_api_curl (POST /api/v1/query), sidecar (dlsidecar tenant YAML table entry matching sidecar/examples/iceberg-sidecar/config/team-alpha.yaml + DuckDB query).
host/port from /api/v1/settings/public public_trino_url; passwords never inlined (os.environ['TRINO_PASSWORD'] etc).
registerEditorAction 'Get code' opens a modal via ctx.openPanel or Modal (language tabs, Copy, Download). Hidden page 'query/snippets' (parent query_editor).
## Acceptance
- [ ] Exact-output vitest per generator incl. SQL with ''' , " and newlines; Python escape logic test; modal prefilled from the editor.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
