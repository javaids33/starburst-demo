# api_events: Event ingest: query_events (+plans), single-writer completed_seq, env/internal mapping, sqlnorm, watermark helper, fixtures

| Field | Value |
| --- | --- |
| Wave | 0 |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | none |
| Depended on by | query_editor_api, query_history, query_detail, jobs_api, schedules, incidents, freshness, workload_classifier, cost_model, lineage, usage, traffic_generator, obs_dashboard, pod_trino_spike, notify_api, anomalies, catalogs_admin_api, gov_owner_inference, connector_health, user_profile, tuning_advisor |
| Sections | platform |

**Wishlist asks fulfilled:** Foundation for all asks; Per-user workload profile; Cost by query and by compute

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/core/events.py`
- `api/console_api/core/event_mapping.py`
- `api/console_api/core/sqlnorm.py`
- `api/console_api/core/watermark.py`
- `api/console_api/core/migrations/010_query_events.sql`
- `api/console_api/testing/events.py`
- `api/console_api/testing/fixtures/`
- `api/tests_events/`
- `scripts/dev/capture_events.sh`
- `scripts/dev/event_sink.py`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Store every Trino query-created/completed event once, correctly ordered for consumers, with canonical fqns, and give
every downstream feature a safe watermark reader. Parallel with api_core/api_trino; contracts in api_core.md are frozen.

## Verified facts (Trino 484, live)
- Payload top-level keys (completed): context, createTime, endTime, executionStartTime, ioMetadata, metadata,
  selectColumnsLineageInfo, statistics, warnings. Created events lack `statistics`.
- `context.environment` = node.environment ('console_dev'); context.user/principal/source/userAgent/queryType present.
- Analysis failure (bad column) on INSERT: FAILED, `ioMetadata.output` null, `metadata.tables` empty.
  Runtime failure (division by zero) on INSERT: output and inputs present. => output_table needs a sqlglot fallback.
- Reading `t$snapshots` yields `metadata.tables` 't$snapshots' and an ioMetadata input table 'a2$snapshots'
  with physicalInputRows. Per-input physicalInputRows/physicalInputBytes exist.
- The compose Trino healthcheck runs `SELECT 1` every 5s as user trino/source trino-cli (infra_ops moves it to
  source console-healthcheck, which ingest drops).
- `http-event-listener.connect-http-headers` exists on 484 (optional env override header).

## query_events (core migration 010)
Columns: id bigserial unique; query_id text PK; env; internal bool; state; query_type; user_name; principal;
groups text[]; source; client_tags text[] default '{}'; client_info; user_agent; remote_client_address;
resource_group; server_version; catalog; schema_name; sql; fingerprint; plan_hash;
tables text[] (canonical fqns from metadata.tables, `$suffix` stripped); meta_tables text[] (fqn$kind reads);
catalogs text[] (distinct catalogs of tables); input_tables text[] (ioMetadata.inputs, stripped);
output_table text; output_table_source ('io'|'parsed'|null); io_inputs jsonb; io_output jsonb; column_lineage jsonb;
create_time; execution_start_time; end_time; queued_s, analysis_s, planning_s, execution_s, cpu_s, wall_s,
scheduled_s (double precision seconds); physical_input_bytes, physical_input_rows, processed_input_bytes,
processed_input_rows, output_bytes, output_rows, written_bytes, written_rows, peak_user_memory_bytes,
peak_total_memory_bytes (bigint); cumulative_memory double; spilled_bytes bigint; completed_splits int;
error_code (errorCode.name), error_type, failure_message; completed_seq bigint unique; received_at.
`query_event_plans(query_id pk references query_events on delete cascade, plan text, json_plan jsonb, operator_summaries jsonb)`
(separate so the hot table stays small; stored only when store_plans and wall_s >= store_plans_min_wall_s, each truncated to 2MB).
Indexes: end_time desc; (user_name, end_time); source; state; (fingerprint, end_time); output_table; completed_seq;
(internal, end_time); GIN client_tags; GIN tables. View `query_events_completed` = rows with completed_seq not null.
`core_watermarks(consumer text pk, value bigint not null default 0, updated_at)`.

## Ingest (core/events.py router + WORKERS)
POST /api/v1/events/trino: respond 202 immediately, enqueue. Parse with `asyncio.to_thread(map_event, body)`
(event_mapping.py, pure). Body with 'statistics' = completed, else created.
- Drop events whose source is in ingest_drop_sources. internal = source in internal_sources or starts with 'console-internal'.
- env = header X-Console-Env if present, else env_map[context.environment], else settings.env.
- output_table: from ioMetadata.output via sqlsafe.fqn; if null and query_type in (INSERT, MERGE, UPDATE, DELETE,
  DATA_DEFINITION, ALTER_TABLE_EXECUTE) parse the SQL with sqlglot (trino dialect) for the INSERT/CTAS/MERGE/UPDATE/DELETE
  target, qualified with event catalog/schema; output_table_source='parsed'.
- **Single writer:** one writer coroutine drains the queue. Created: insert on conflict do nothing.
  Completed: in one transaction take `pg_advisory_xact_lock(hashtext('console_completed_seq'))`, upsert the row,
  assign completed_seq = nextval only if it was null, never regress a terminal state. The lock makes seq order equal
  commit order, so `completed_seq > watermark` readers never skip rows. Replays are idempotent.
- After commit publish bus query.created/query.completed (row minus plans/io_* fields).
- Workers: retention (hourly, batches of 5000, event_retention_days); reaper (hourly: non-terminal rows older than 6h ->
  state 'UNKNOWN', with completed_seq assigned so watermark consumers see them; cluster/live views exclude them).
Read endpoints: GET /api/v1/query_events?user&source&state&query_type&tag&table&since&until&q&env&internal=false&limit(50,max 500)&offset
-> {items,total} (no plan/io fields); GET /api/v1/query_events/{id} full row + plans; GET /api/v1/query_events/stats?since&bucket=hour|day
-> [{bucket,total,failed,p50_wall_s,p95_wall_s,cpu_s}].

## core/sqlnorm.py
normalize_sql (strip comments; lowercase outside quoted identifiers; string/number literals -> ?; IN (?, ?) -> IN (?);
collapse whitespace; drop trailing ;); fingerprint(sql)=sha1(normalized)[:16]; plan_hash(json_plan)=sha1 of node-name tree [:16] or None.

## core/watermark.py (FROZEN; every query_events consumer uses it)
`async with watermark.batch(ctx, consumer, limit=500, include_internal=False, with_plans=False) as rows:` yields rows of
query_events_completed with completed_seq > stored value ordered by completed_seq; on clean exit stores max(seq);
on exception stores nothing. `await watermark.get/reset(ctx, consumer, value=0)`. Consumers must still be idempotent.

## Test kit (your part)
testing/events.py: `make_trino_event(kind, query_id, sql, user, source, client_tags, query_type, state,
inputs=[(fqn, cols, snapshot_id)], output=(fqn, [(col, [(src_fqn, src_col)])]), failure=(name, type, msg), wall_s, cpu_s,
end_time, environment='console_dev', ...)` producing the real payload shape. JSON fixtures captured live:
created_select, completed_select, completed_insert, completed_failed_analysis, completed_failed_runtime,
completed_meta_read. scripts/dev/capture_events.sh runs a throwaway python container on network trino-console_default with
alias `api` (event_sink.py appends bodies to a jsonl) when the real api is down; document it.

## Acceptance
- [ ] trino CLI SELECT produces one FINISHED row with fingerprint; healthcheck-source events are dropped.
- [ ] Failed analysis INSERT stores error_type USER_ERROR and output_table (source 'parsed'); INSERT..SELECT fills output_table, column_lineage, io_inputs snapshotId.
- [ ] `t$snapshots` read stores tables ['iceberg.x.t'] and meta_tables ['iceberg.x.t$snapshots'].
- [ ] Completed-before-created arrival -> one FINISHED row; 5MB body accepted; replay does not change completed_seq.
- [ ] Concurrency test: 200 completed events through 4 parallel ingest calls -> a consumer polling during ingest sees every row exactly once.
- [ ] env from context.environment 'console_prod' maps to 'prod'; header override wins.
- [ ] Reaper marks a 7h-old created-only row UNKNOWN.

## Tests
sqlnorm (12+ cases), mapping over every fixture, watermark gap test (pg_db), reaper, retention. Tests in api/tests_events/.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
