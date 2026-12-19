# freshness: Last-refreshed tracker for every table/view/MV with SQL surface and badges

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | managed_mv_api, freshness_sla, lineage_ui |
| Sections | Observability, Data |

**Wishlist asks fulfilled:** "Last refreshed" on every MV and table

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/freshness/`
- `ui/src/features/freshness/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
freshness_tables(catalog, schema_name, table_name, kind ('table'|'view'|'mv'), last_data_change_at timestamptz,
last_snapshot_id bigint, last_writer, last_query_id, source ('event'|'snapshot'), last_checked_at, dropped bool,
PK(catalog, schema_name, table_name)).
Trino-facing view `console_public.console_freshness(catalog_name, schema_name, table_name, kind, last_refreshed_at,
age_minutes, last_writer, last_query_id)` -> `SELECT * FROM postgres.console_public.console_freshness` from any Trino client.
Service 'freshness': get(fqn) -> {last_data_change_at, kind, last_writer, last_query_id, source, last_snapshot_id} | None;
list(stale_minutes) -> [ {fqn, ...} ]; set_kind(fqn, kind) (managed_mv calls it). Freshness never calls managed_mv.

## Feeders (data changes only; maintenance excluded)
1. Watermark consumer 'freshness': FINISHED, output_table set, written_rows > 0, query_type not ALTER_TABLE_EXECUTE and
   SQL not matching `ALTER TABLE .. EXECUTE` -> upsert end_time, user, query_id (source 'event').
2. Worker every 5 min: per Iceberg catalog, batches of 20 tables in one UNION ALL:
   `SELECT max(committed_at), max_by(snapshot_id, committed_at) FROM "t$snapshots" WHERE operation IN ('append','overwrite','delete')`.
   Upsert when newer. Views: kind 'view', last_refreshed = max over upstream tables via lineage.upstream when available, else null.
   Not listed anymore -> dropped=true. One table erroring never stops the scan. Source 'console-internal'.
3. Optional (setting stamp_comments, default off, per-schema allowlist): after an event update, merge_tail the table
   COMMENT with {last_refreshed} at most once per hour per table.

## API (/api/v1/freshness)
GET /?catalog&schema&stale_minutes -> {items}; GET /{c}/{s}/{t}; POST /refresh (admin); GET/PUT /settings (admin).

## UI
registerTableBadge FreshnessBadge 'refreshed 3h ago' (green < 24h, amber < 72h, else red; follows freshness_sla status when
useFeatureInstalled('freshness_sla') via /api/v1/freshness_sla/status). Page: section Observability, path 'observability/freshness'.

## Acceptance
- [ ] INSERT into iceberg.demo.t updates within 10s; `ALTER TABLE .. EXECUTE optimize` does NOT change last_data_change_at.
- [ ] Worker populates demo tables on startup; trino CLI reads postgres.console_public.console_freshness; dropped flagged.
- [ ] Unit tests: event upsert, maintenance exclusion, batched SQL.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

## S9 update: stale-first, paged, owned list

- `GET /api/v1/freshness` now accepts `sort=overdue` (never-refreshed first, then oldest change; default `name` keeps schema order),
  `limit` (1..5000) and `offset`, `team` and `owner` (exact, case-insensitive, matched against effective gov_tags contacts).
  Response: `{items, total, limit, offset}`; `total` is the count before paging. Every item carries `owner` and `team`
  (gov_tags contact inheritance, resolved in one query per page; blank when gov_tags is not loaded).
- `GET /api/v1/freshness/teams` lists distinct teams for the filter.
- UI: the Stale filter defaults to `> 24h` (option `All tables` disables it), rows are most-overdue first, 200 per page with Prev/Next,
  Team filter and Team column, Owner column filled from gov_tags (SLA owner as fallback), "My tables" filters server-side by owner.
- Acceptance: `api/tests_acceptance/test_s9_freshness_list.py`.
