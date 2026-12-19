# catalog_explorer_api: Catalog explorer API: tree, table detail, comments, maintenance and guarded DDL actions

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | yes |
| Depends on | [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | pod_config_builder, explorer_search |
| Sections | Data |

**Wishlist asks fulfilled:** Starburst/Galaxy-style web console; "Last refreshed" on every MV and table

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/catalog_explorer/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Read and manage catalog objects (feature id `catalog_explorer`). No tables. All identifiers via core.sqlsafe (400 on invalid).
Crawls use source 'starkey-internal'; user-initiated actions use source 'starkey-catalog_explorer' and run as the caller.

## API (/api/v1/catalog_explorer)
- GET /tree?catalog=&schema= -> {catalogs:[{name, connector}]} | {schemas:[name]} | {tables:[{name, type}]} (30s cache).
- GET /table/{c}/{s}/{t} -> {type, connector, comment, columns:[{name, type, nullable, comment}], ddl, is_iceberg}
  (information_schema.columns, system.metadata.table_comments, SHOW CREATE TABLE/VIEW).
- PUT /table/{c}/{s}/{t}/comment {comment}; PUT /table/{c}/{s}/{t}/columns/{col}/comment {comment}
  (COMMENT ON TABLE/VIEW/COLUMN; preserves any `[starkey:...]` tail via core.comments.merge_tail).
- POST /maintenance {catalog, schema, table, action, params} allowlist: optimize, expire_snapshots (retention_threshold '7d'),
  remove_orphan_files ('7d'), drop_extended_stats, analyze -> {sql, columns, rows, error} (Trino errors verbatim).
- DDL (require_admin; body must include confirm == object name):
  POST /schemas {catalog, schema}; DELETE /schemas/{c}/{s}?confirm= (non-empty -> 409 with Trino error);
  DELETE /table/{c}/{s}/{t}?confirm= (DROP TABLE or DROP VIEW by type); POST /table/{c}/{s}/{t}/rename {new_name, confirm};
  POST /ctas {catalog, schema, table, sql} (CREATE TABLE AS from a SELECT; validated single SELECT via sqlglot).

## Acceptance
- [ ] /tree lists iceberg, postgres, tpch, tpcds, memory, jmx, system; table detail of iceberg.demo.t.
- [ ] Column comment edit persists and keeps a tail; optimize returns counts; expire_snapshots 0d returns the Trino error.
- [ ] Non-allowlisted action / injected identifier -> 400; non-admin DDL -> 403; wrong confirm -> 400.
- [ ] create schema -> rename table -> drop table -> drop schema round trip in iceberg.scratch_catalog_explorer (integration).

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
