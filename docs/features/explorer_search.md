# explorer_search: Global search across tables, columns, saved queries ranked by popularity

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | M / 3 |
| Low-hanging fruit | no |
| Depends on | [usage](usage.md), [catalog_explorer_api](catalog_explorer_api.md), [query_editor_api](query_editor_api.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Data |

**Wishlist asks fulfilled:** Smarter autocomplete

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/explorer_search/`
- `ui/src/features/explorer_search/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
explorer_search_index(object_type ('table'|'view'|'column'|'saved'), fqn, name, column_name default '', comment, tsv tsvector generated, updated_at,
PK(object_type, fqn, column_name)); GIN(tsv); pg_trgm on name (CREATE EXTENSION IF NOT EXISTS pg_trgm in the migration).
Worker 10 min + POST /reindex: information_schema of every catalog except system/jmx, table comments, shared query_editor_saved; batched upserts; vanished deleted.
## API
GET /api/v1/explorer_search/?q&types&limit -> hits ranked ts_rank + trigram similarity + log1p(reads_30d from usage_popularity).
## UI
registerTopbarItem search box (150ms debounce, keyboard nav, grouped). Enter opens /catalogs/... ; Shift+Enter copies the fqn.
## Acceptance
- [ ] 'nation' finds tables and columns; more-used ranks higher; dropped table gone after reindex; 2000 tables reindex < 60s.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

## S9 additions (platform-engineer review)

- `GET /?q&types&limit&offset` adds `offset` (response echoes `offset`; `total` is the full match count).
- Query tokens `tag:key|value|key=value`, `owner:`, `team:`, `domain:` (quote values with spaces) filter via `gov_tags_tags` / `gov_tags_contacts`
  (object, column or schema level). A filter-only query (`tag:contains_pii`) is valid. Without gov_tags tables, filters match nothing.
- Ranking: `certified` tag +1.5, `*_legacy` with zero reads -1.5, column hits -0.5 so tables lead.
- UI `/search`: type chips (All, Tables, Views, Columns, Saved queries; `types` URL param), Previous/Next paging (50 per page).
- Acceptance: `api/tests_acceptance/test_s9_explorer_search.py`.
