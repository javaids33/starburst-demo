# query_editor: Query editor UI: Monaco tabs, run/cancel/explain, results grid, history, saved queries

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | business_logic, nl2sql_ui |
| Sections | Query |

**Wishlist asks fulfilled:** Starburst/Galaxy-style web console; Smarter autocomplete; Query workshop to code

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/query_editor/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
The default landing page (section Query, path 'query'). Uses the query_editor_api contract (same wave).

## Layout
- Left: lazy tree catalogs > schemas > tables > columns (runSql on system.metadata.catalogs / information_schema, 60s cache);
  double-click inserts the fqn.
- Centre: MonacoSql, multiple tabs persisted to localStorage 'console.editor.tabs'; catalog/schema pickers.
  Toolbar: Run (Ctrl+Enter: selection or the statement under the cursor; split on ';' outside quotes/comments), Run all,
  Cancel, Format (sql-formatter), Explain, Explain analyze, then getEditorActions() buttons with
  ctx {sql, selection, catalog, schema, setMarkers, openPanel, insertText} (sql_lint 'Validate', code_snippets 'Get code',
  managed_mv 'Save as MV' plug in here). Reads ?sql=&catalog=&schema= into a new tab.
- Bottom tabs: Results (DataTable, Load more via results?token, row count, elapsed, CSV), Stats (/query/{id}/info + link
  /insights/queries/{id}), Messages (error with Monaco marker at line:col), Plan (EXPLAIN output), plus panels opened by actions.
- Right drawer: History (/api/v1/query_editor/history), Saved (search, open, star, share toggle, save current tab).
All queries: source 'console-editor', clientTags ['console','feature:query_editor'].

## Autocomplete
Monaco CompletionItemProvider, debounce 150ms. If useFeatureInstalled('autocomplete'): GET /api/v1/autocomplete/suggest?prefix&context_sql&cursor&catalog&schema.
Else local: catalogs, schemas, tables after FROM/JOIN, columns after alias. (regex FROM x a), functions from cached SHOW FUNCTIONS.
Merge registerCompletionSource providers.

## Acceptance
- [ ] Ctrl+Enter on SELECT * FROM tpch.tiny.nation shows 25 rows < 3s; > 1000 rows pages via Load more.
- [ ] Cancel stops tpch.sf100.lineitem count(*); syntax error underlines the position.
- [ ] Cursor in the 2nd of two statements runs only the 2nd; 'FROM tpch.tiny.' suggests nation (local fallback).
- [ ] History shows the run within 5s; saved CRUD; tabs survive reload; ?sql= prefill; a test editor action receives ctx and can set markers.
- [ ] vitest: statement splitting (quotes, comments, $$), action ctx.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
