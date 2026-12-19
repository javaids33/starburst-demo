# sql_lint: SQL validation and dry-run (EXPLAIN VALIDATE/IO, risky statement warnings)

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | business_logic, import_sql |
| Sections | Query |

**Wishlist asks fulfilled:** Self-service workflows; Better import

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/sql_lint/`
- `ui/src/features/sql_lint/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API (/api/v1/sql_lint)
POST /check {statements[], catalog, schema} -> {diagnostics:[{idx, severity, message, line, col}], io:[{idx, reads:[fqn], writes: fqn|null}]}.
Per statement: EXPLAIN (TYPE VALIDATE) (verified to accept DDL such as DROP and CTAS); EXPLAIN (TYPE IO, FORMAT JSON) for
inputTableColumnInfos/outputTable (DELETE has no outputTable -> sqlglot target); sqlglot warnings: DROP/TRUNCATE, DELETE/UPDATE without WHERE,
write to a catalog different from the context. Service 'sql_lint': check(statements, catalog, schema), io(sql). No tables.
## UI
registerEditorAction 'Validate': ctx.setMarkers(diagnostics) and ctx.openPanel('Reads/Writes', ...).
## Acceptance
- [ ] Misspelled table -> error diagnostic; CTAS reads+writes; DROP and DELETE without WHERE flagged; 10 statements < 5s with no data scanned.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

## Findings (implementation)

- Trino reports line-1 error columns counted from the `EXPLAIN (TYPE VALIDATE) ` prefix (24 chars); the service subtracts it so diagnostics are relative to the statement text.
- `EXPLAIN (TYPE IO)` on `CREATE TABLE ... AS SELECT` creates the target table on the memory connector (checked on Trino 484). sql_lint therefore runs IO on the CTAS SELECT body only; writes come from the sqlglot target.
- `EXPLAIN (TYPE VALIDATE)` creates nothing (checked for CTAS and DROP).
- Non-explainable statements (`USE`, `SHOW TABLES` without a catalog) report Trino's own error; that is the expected behaviour.
