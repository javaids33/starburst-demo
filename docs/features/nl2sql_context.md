# nl2sql_context: NL-to-SQL schema context builder

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [usage](usage.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | nl2sql_assistant |
| Sections | Query |

**Wishlist asks fulfilled:** NL to SQL on Trino

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/nl2sql_context/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
nl2sql_context_tables(fqn pk, comment, columns jsonb [{name, type, comment}], popularity int, sample_rows jsonb, updated_at);
nl2sql_context_joins(a, b, count) from co-occurrence in query_events.tables (30d).
## Worker (10 min, idempotent, failing catalog skipped)
Excludes system, information_schema, jmx and configured catalogs. Samples (SELECT * LIMIT 3) only for tpch/tpcds/iceberg demo schemas;
columns in gov_tags_sensitive_columns omitted when that view exists.
## Contract
GET /api/v1/nl2sql_context/prompt?question&catalog&schema&budget_tokens=6000 -> {context, tables:[fqn]}; rank by keyword overlap + log popularity;
compact DDL-like blocks + join hints; within budget at 4 chars/token. Service 'nl2sql_context': prompt(...).
## Acceptance
- [ ] Context includes iceberg.demo.t columns/comments; never exceeds budget; most relevant first (fixture); pii excluded from samples.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
