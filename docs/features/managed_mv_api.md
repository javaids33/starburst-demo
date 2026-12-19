# managed_mv_api: Managed materialized views on Iceberg REST (versioned CTAS + view swap + freshness)

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | [jobs_api](jobs_api.md), [schedules](schedules.md), [freshness](freshness.md), [lineage](lineage.md) |
| Depended on by | import_dbt, mv_groups, workflow_state_iceberg, event_triggers |
| Sections | Workflows |

**Wishlist asks fulfilled:** Coordinated MV refresh; "Last refreshed" on every MV and table; Observability for cron-scheduled MVs

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/managed_mv/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Background
Trino 484 cannot create materialized views on the Iceberg REST catalog; Trino Console owns MVs. Verified: CREATE OR REPLACE VIEW and
ALTER TABLE RENAME work on REST. Feature id `managed_mv`; UI is managed_mv_ui.

## Data (producer contract)
managed_mv_defs(id serial, catalog, schema_name, name, definition_sql, refresh_mode ('replace'|'append_incremental'), incremental_key,
owner, team, description, depends_on text[] (EXPLAIN (TYPE IO, FORMAT JSON) inputs), live_version int, job_id uuid, keep_versions int default 2,
created_at, updated_at (app-maintained on every change)).
managed_mv_refreshes(id, mv_id, job_run_id, state, started_at, finished_at, physical_table, source_snapshots jsonb {fqn: snapshotId}, rows_written, error).
View managed_mv_refreshes_v(refresh_id, mv_id, target_fqn, physical_table, state, started_at, finished_at, duration_s, rows_written, error, job_run_id).

## Refresh (replace)
1 CTAS <name>__v<N+1>; 2 CREATE OR REPLACE VIEW <name> AS SELECT * FROM <name>__v<N+1>; 3 COMMENT ON VIEW via core.comments.merge_tail
(keys mv=true, last_refreshed=<iso>); 4 drop versions beyond keep_versions. On failure the previous version stays live.
append_incremental: INSERT rows with incremental_key > max(incremental_key) of live. Source snapshots from the CTAS query's
query_events.io_inputs (poll by query_id <= 10s), fallback head of t$snapshots.
Register job_action 'managed_mv.refresh' {mv_id}; each MV auto-creates a job via jobs.create_job (generated=true,
generated_by='managed_mv') so MVs compose into DAGs; schedule_target 'mv' enqueues that job (the job publishes run.finished).
On success: freshness.set_kind(fqn,'mv'), lineage node kind 'mv'. On failure: incidents.open(kind='refresh_failed', fqn, dedup 'mv:<fqn>'); success resolves.
Service 'managed_mv': get(fqn), staleness(id), refresh(id), managed_fqns() (view + physical fqns; bundle ddl provider excludes them).
bundle_provider 'managed_mv' (order 45, by fqn name).

## API (/api/v1/managed_mv)
CRUD /mvs; POST /mvs/{id}/refresh; GET /mvs/{id}/refreshes; GET /mvs/{id}/staleness -> {stale, sources:[{fqn, stored, head}]};
POST /adopt-registry (admin): import deploy/seed/graph/registry.json marts (already in `<name>__v1` + view layout; live_version=1).

## Acceptance
- [ ] MV 'SELECT nationkey, count(*) ...' queryable with snapshot ids recorded; a concurrent SELECT loop never sees empty/partial data.
- [ ] Insert into source -> stale; refresh -> fresh; comment tail visible in system.metadata.table_comments; > 2 versions dropped; failed refresh keeps old version.
- [ ] adopt-registry adopts the 4 seeded marts without DDL errors.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
