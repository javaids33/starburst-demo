# repl_jobs: Managed incremental replication jobs into Iceberg (full + watermark MERGE)

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | [catalogs_admin_api](catalogs_admin_api.md), [schedules](schedules.md), [source_dbs](source_dbs.md), [incidents](incidents.md) |
| Depended on by | repl_schema_drift, repl_reconcile, repl_ui, repl_cdc |
| Sections | Workflows |

**Wishlist asks fulfilled:** Managed, incremental replication from other warehouses into Iceberg

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/repl_jobs/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
repl_jobs_jobs(id, name unique, source_catalog, src_schema, src_table, target_catalog default 'iceberg', target_schema, target_table, mode ('full'|'incremental'),
pk_columns text[], cursor_column, lookback_seconds default 0, enabled, paused_reason, created_at); repl_jobs_state(job_id pk, watermark text, last_success_at);
repl_jobs_runs(id uuid, job_id, trigger, started_at, finished_at, status, rows_read, rows_written, trino_query_ids text[], error). View repl_jobs_runs_v.
## Run
pg advisory lock per job. First run: CREATE TABLE target WITH (format_version=2) AS SELECT * FROM src WITH NO DATA.
incremental: new_wm = max(cursor) of the stage read first; MERGE INTO target t USING (SELECT * FROM src WHERE cursor > wm - lookback AND cursor <= new_wm) s
ON pk equality WHEN MATCHED THEN UPDATE SET all WHEN NOT MATCHED THEN INSERT; save new_wm only after MERGE success (MERGE from JDBC source per docs/trino-verified.md).
full: CTAS <target>__staging, DELETE FROM target, INSERT ... SELECT, DROP staging (non-atomic; documented).
Before each run, repl_schema_drift.check(job_id) when present; 'paused' stops. Source 'starkey-repl_jobs', tags job/run; rows_written from query_events.
schedule_target 'repl' -> run_id; every run calls core.runs.finish(target_type='repl', outputs=[target fqn]) (incidents opens run_failed from it).
## API (/api/v1/repl_jobs)
CRUD /jobs; POST /jobs/{id}/run; GET /jobs/{id}/runs; POST /jobs/{id}/reset-watermark (admin); POST /jobs/{id}/pause|resume.
## Acceptance
- [ ] Incremental from src-postgres orders replicates inserts/updates; counts match after GEN_PAUSE; rerun with no changes writes 0 and keeps watermark.
- [ ] Mid-run failure keeps watermark; overlapping triggers serialized; exact MERGE SQL unit-tested; run.finished once per run.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
