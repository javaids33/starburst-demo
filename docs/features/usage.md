# usage: Table/column usage analytics, popularity, trending, unused tables and data products

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | autocomplete, impact_analysis, nl2sql_context, explorer_search, health_score, seed_demo_config, reliability_ui |
| Sections | Insights |

**Wishlist asks fulfilled:** Usage analytics for published data; Focus quality where usage is highest; Smarter autocomplete

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/usage/`
- `ui/src/features/usage/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
usage_table_daily(day, fqn, user_name, queries, bytes_read, rows_read, failed, PK(day, fqn, user_name));
usage_column_daily(day, fqn, column_name, user_name, queries, PK(day, fqn, column_name, user_name));
usage_processed(query_id pk); usage_products(id, name unique, description, owner, tag);
usage_product_members(product_id, fqn) (data products contract used by health_score).
Views usage_table_30d(fqn, queries, distinct_users, last_used, score = queries + 3*distinct_users);
usage_popularity(fqn, reads_30d, users_30d). `features/usage/contract.py` GOLDEN fixture for dependents.

## Ingest
Watermark consumer 'usage' (internal excluded): tables from input_tables else tables; columns from io_inputs[].columns;
skip catalogs system, jmx, schema information_schema, tag feature:quality_checks. Retention 400 days.

## API (/api/v1/usage)
GET /tables/top?since&by=queries|users|bytes&catalog&limit; GET /tables/{fqn}/usage?days=90 (series, top users, workload types via
workload_classifier_v if present); GET /columns?table=fqn; GET /trending?window=7; GET /unused?days=30; GET /popularity?fqns=;
CRUD /products; GET /products/{id}/usage.

## UI (section Insights, path 'insights/usage')
Top tables, bestsellers card, trending with sparklines, unused list, data product manager. registerTableTab 'Usage'.

## Acceptance
- [ ] 3 queries by 2 users -> queries 3, users 2; system catalogs excluded; doubled queries trend positive; unused correct; product usage dedups; replay idempotent.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

## S9 additions (platform-engineer review)
- `GET /tables/{fqn}/usage` also returns `by_source` (raw `query_events.source`), `by_tool` (normalised via `tools.normalize_tool`, e.g.
  "Superset 2.1" -> `superset`, exact distinct users per tool) and `by_team` (teams members + exact user mappings; "Unassigned" otherwise).
- `GET /tables/top?group_by=table|source|tool|team` ranks clients instead of tables (query_events based; `by`, `since`, `catalog` apply).
- `GET /unused` sorts longest-idle first with never-read last; filters `catalog`, `schema`, `min_age_days` (skips objects first seen
  more recently than N days); rows carry `first_seen`.
- `GET /popularity` with no `fqns` returns the top 50 tables by 30d reads.
- UI: Top tables "Group by" (Table/Tool/Team/Raw source); table Usage tab shows Tools and Teams bars; Unused tab has schema and min-age filters.
- Demo note: set `CONSOLE_EVENT_RETENTION_DAYS=200` so the 90-day backfill survives (deploy config, not changed here).
