# jobs_api: SQL job registry (versioned) and run engine with retries, session carry-over, cancel and actions

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | dags, managed_mv_api, refresh_history, iceberg_maintenance, workflow_templates, workflow_dashboard, dag_edge_inference, import_sql, import_dbt, import_airflow, workflow_state_iceberg, workflow_rbac, event_triggers |
| Sections | Workflows |

**Wishlist asks fulfilled:** Ordered dependencies (a DAG) for SQL jobs; Self-service workflows; Observability for cron-scheduled MVs

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/jobs/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Feature id `jobs`. The run engine everything else enqueues into (DAG nodes, MVs, maintenance, templates).

## Data (producer contract)
- jobs_jobs(id uuid pk, name text unique, owner, team, description, enabled bool, retries int default 1,
  retry_backoff_s int default 30, timeout_s int default 3600, catalog, schema_name, current_version int, template_id,
  labels jsonb, generated bool default false, generated_by text, created_at).
- jobs_versions(job_id, version, statements jsonb, params jsonb, session jsonb default '{}', created_by, created_at, PK(job_id, version)).
  statement = {kind:'sql', sql} | {kind:'action', action:<job_action name>, args}.
- jobs_runs(id uuid pk, job_id, version, trigger ('manual'|'cron'|'dag'|'data'|'api'), state ('queued'|'running'|'succeeded'|'failed'|'cancelled'),
  attempt int, params jsonb, run_as, extra_tags text[], queued_at, started_at, finished_at, heartbeat_at, error, outputs text[]).
- jobs_run_statements(run_id, idx, trino_query_id, state, started_at, finished_at, rows bigint, result jsonb, error).
- View jobs_runs_v(run_id, job_id, job_name, team, generated, version, trigger, state, attempt, run_as, queued_at, started_at,
  finished_at, duration_s, error, outputs).

## Engine (worker)
Claim queued runs FOR UPDATE SKIP LOCKED. Run statements in order as run_as with source 'console-jobs', client_tags
console_tags('jobs', job=id, run=run_id) + extra_tags, session = version.session merged with any set_session returned
by earlier statements (SET SESSION carries over within a run). ${name} params: identifiers validated, literals via sql_literal.
Action statements call registry job_action(ctx, args, run). Retry the whole run up to `retries` with backoff; then failed,
remaining statements skipped. outputs = output_table of each statement (from query_events by trino_query_id, fallback
sql_lint-style sqlglot parse). Heartbeat 15s; on start re-queue running runs with heartbeat older than 2 min.
Every terminal transition calls core.runs.finish(target_type='job', target_name=name, outputs=outputs) exactly once.
run_as = effective_run_as(caller, requested). Optional authz: registry authz 'workflow_rbac'(user, 'edit'|'run', {type:'job', team}) -> 403.
If registry service 'workflow_rbac' exists, PUT/POST call check_writes(team, statements) and reject (422) violations.

## Registry
service 'jobs' (create_job(spec) -> id, update_job, enqueue_run(job_id, trigger, params, run_as, extra_tags=()) -> run_id, get_run);
schedule_target 'job'; bundle_provider 'jobs' (order 40): jobs/<name>.yaml, generated jobs skipped.

## API (/api/v1/jobs)
GET/POST /jobs (0 or > 100 statements 422; duplicate name 409); GET/PUT/DELETE /jobs/{id} (PUT -> new version; generated -> 409);
GET /jobs/{id}/versions, /jobs/{id}/versions/{v}; POST /jobs/{id}/rollback {version}; POST /jobs/{id}/run {params};
GET /runs?job_id&state; GET /runs/{id} (with statements); POST /runs/{id}/cancel. If service 'sql_lint' exists PUT returns its warnings.

## Acceptance
- [ ] PUT creates v2, v1 unchanged; rollback to v1 creates v3. 2-statement job on iceberg.scratch_jobs succeeds with query ids + outputs.
- [ ] SET SESSION query_max_run_time in statement 1 applies to statement 2.
- [ ] Failing statement retries then fails, rest skipped; cancel works; queries carry run tag; stale run re-queued (fake clock).
- [ ] assert_run_finished_once for success, failure, cancel; actions dispatched; non-admin run_as forced to caller.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
