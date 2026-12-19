# autocomplete: Popularity-ranked context-aware SQL autocomplete endpoint

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [usage](usage.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | none |
| Sections | Query |

**Wishlist asks fulfilled:** Smarter autocomplete

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/autocomplete/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Contract (query_editor calls it when installed)
GET /api/v1/autocomplete/suggest?prefix&context_sql&cursor&catalog&schema -> [{kind: catalog|schema|table|column|function|keyword, label, insert_text, detail, score, usage_count}].
## Design
Metadata cache (TTL 60s, lazy per catalog/schema) from system.metadata.catalogs and <cat>.information_schema.tables/columns; functions from SHOW FUNCTIONS (1h).
Crawls source console-internal. Tokenizer context: after FROM/JOIN tables or catalog./schema. continuations; after alias. that alias's columns;
SELECT list columns of FROM tables. Score = log1p(reads_30d from usage_popularity / usage_column_daily)*10 + prefix boost + exact-case bonus
+ 5 if the current user read it in 7 days; alphabetical fallback. POST /refresh clears caches.
## Acceptance
- [ ] 'FROM ice' -> iceberg first; 'FROM iceberg.demo.' -> t; alias 'x.' -> t's columns; seeded usage ranks higher table first; < 300ms warm; works without usage data.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
