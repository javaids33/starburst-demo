# dags: SQL DAGs: definition, validation, dependency-ordered execution with hold-and-explain

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | [jobs_api](jobs_api.md), [schedules](schedules.md) |
| Depended on by | workflow_dashboard, dag_edge_inference, import_sql, import_dbt, import_airflow, workflow_ui, mv_groups, workflow_state_iceberg, workflow_rbac, event_triggers |
| Sections | Workflows |

**Wishlist asks fulfilled:** Ordered dependencies (a DAG) for SQL jobs; Coordinated MV refresh

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/dags/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
dags_dags(id uuid pk, name unique, owner, team, description, current_version, max_parallel int default 4, generated bool, generated_by, created_at, updated_at).
dags_versions(dag_id, version, nodes jsonb [{key, job_id, job_version (null=latest), trigger_rule ('all_success'|'all_done'|'one_success'), hold_until_fresh bool}],
edges jsonb [{from, to}], created_by, created_at, PK(dag_id, version)).
dags_runs(id uuid pk, dag_id, version, state ('running'|'succeeded'|'failed'|'held'|'cancelled'), trigger, params jsonb, run_as, started_at, finished_at).
dags_node_runs(dag_run_id, node_key, state ('pending'|'queued'|'running'|'succeeded'|'failed'|'upstream_failed'|'held'|'skipped'), job_run_id, hold_reason, started_at, finished_at, PK(dag_run_id, node_key)).
Views dags_runs_v(run_id, dag_id, dag_name, team, generated, version, state, trigger, started_at, finished_at, duration_s, failed_nodes int, held_nodes int)
and dags_node_runs_v(run_id, dag_id, dag_name, node_key, job_id, job_name, state, job_run_id, hold_reason, started_at, finished_at).

## Validation on save
Kahn cycle detection (422 with the cycle path), unknown job ids, self edges, <= 200 nodes.

## Engine (worker, 2s)
For running dag_runs compute ready nodes by trigger rule; enqueue via jobs.enqueue_run(trigger='dag', run_as, extra_tags=['dag:<id>', 'dagrun:<run>'])
respecting max_parallel; observe run.finished (target_type job). A node whose rule cannot be satisfied -> upstream_failed, or held
(hold_until_fresh) with hold_reason 'held: upstream <key> (<job name>) failed in run <id>: <error first 200 chars>'.
only_nodes runs mark other nodes 'skipped' with reason. Row locks keep it idempotent. Terminal -> core.runs.finish(target_type='dag',
outputs = union of node outputs).

## Registry
schedule_target 'dag'; service 'dags' (create_or_replace_generated(name, nodes, edges, generated_by), run, plan);
bundle_provider 'dags' (order 50): nodes reference jobs BY NAME (job_name), generated DAGs skipped. Optional authz 'workflow_rbac'.

## API (/api/v1/dags)
CRUD /dags (PUT -> new version; generated read-only 409); GET /dags/{id}/versions; POST /dags/{id}/run {params, only_nodes?};
GET /runs?dag_id; GET /runs/{id} (node runs); POST /runs/{id}/retry_failed (failed, upstream_failed, held only); POST /runs/{id}/cancel.

## Acceptance
- [ ] Diamond A,B -> C runs C after both; cycle 422 with path; B failing -> C upstream_failed naming B; retry_failed re-runs only B and C.
- [ ] all_done runs C after B fails; max_parallel=1 never overlaps; run.finished once per dag run; 3-node CTAS DAG on iceberg in order (integration).
- [ ] Unit tests with a fake jobs service.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

## Findings (Acme Retail scenario, scripts/scenario/acme_retail.py)

- run.finished `outputs` for a **failed** DAG run are now the outputs its failed / upstream_failed / held nodes produced in
  their last successful run of the DAG (what the run left stale), not the union of what healthy nodes wrote. The union made
  `run_failed` incidents and subscription notices name tables that refreshed fine ("failed writing stg_orders").
  Succeeded runs still report the union.
- A retried run (`retry_failed`) that then succeeds publishes no second run.finished, so the engine resolves the DAG's
  `run_failed` incidents itself (incidents service, dedup prefix `dag:<id>:`).
