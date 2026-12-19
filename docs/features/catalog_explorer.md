# catalog_explorer: Catalog explorer UI: tree, table page, extension tabs, DDL actions

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | none |
| Sections | Data |

**Wishlist asks fulfilled:** Starburst/Galaxy-style web console

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/catalog_explorer/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Section Data, path 'catalogs/*' (NOT data/* -- tool pages own the data/ prefix). Uses catalog_explorer_api contract.

## Layout
Routes: /catalogs, /catalogs/:catalog, /catalogs/:catalog/:schema, /catalogs/:catalog/:schema/:table.
Left tree with filter box. Table page header: name, type, connector, getTableBadges(); actions Open in editor, Rename, Drop
(ConfirmDialog with typedName, hidden for non-admins via 403 handling).
Built-in tabs: Overview (inline-editable comment), Columns (inline comment edit), Sample (SELECT * LIMIT 100 via runSql),
DDL, Stats (SHOW STATS FOR), Maintenance (buttons + ConfirmDialog). Then `<TableExtensionsView>` tabs sorted by order
(iceberg_metadata, storage_growth, usage, gov_tags, lineage_ui, iceberg_maintenance ...). Right sidebar:
getFeaturePanels('table.sidebar'). Schema page: tables list + Create table from SELECT (CTAS) + Drop schema. Catalog page: schemas + Create schema.

## Acceptance
- [ ] /catalogs/iceberg lists schemas (no collision with data/iceberg); iceberg > demo > t opens.
- [ ] Sample shows <= 100 rows; comment edit persists; maintenance optimize shows counts.
- [ ] A tab registered from a test module appears; a 'table.sidebar' panel renders.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
