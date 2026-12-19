# schedules: Generic cron scheduler for jobs, DAGs, MVs, checks and replication

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | no |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | dags, managed_mv_api, quality_checks, iceberg_maintenance, calendar, repl_jobs, import_airflow, profile_to_check |
| Sections | Workflows |

**Wishlist asks fulfilled:** Ordered dependencies (a DAG) for SQL jobs; Coordinated MV refresh; Calendar view for schedules

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/schedules/`
- `ui/src/features/schedules/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
- schedules_schedules(id uuid pk, name, target_type, target_id, target_name, params jsonb, cron, timezone default 'UTC', enabled,
  misfire_policy ('skip'|'run_once'), max_concurrent int default 1, failure_limit int default 5, consecutive_failures int,
  next_run_at, last_run_at, owner, est_duration_s int, created_at).
- schedules_fires(id, schedule_id, scheduled_for, fired_at, target_run_id, state ('fired'|'skipped'|'succeeded'|'failed'|'cancelled'),
  reason, finished_at, duration_s).
- View schedules_fires_v(fire_id, schedule_id, schedule_name, target_type, target_id, target_name, scheduled_for, fired_at,
  finished_at, state, duration_s, target_run_id).

## Worker (10s tick)
Claim due schedules FOR UPDATE SKIP LOCKED; call registry schedule_target(target_type)(ctx, target_id, params, 'cron');
missing target -> fire 'skipped' reason. Insert fire + advance next_run_at (croniter, zoneinfo) in the same transaction.
misfire skip/run_once; open fires >= max_concurrent -> skipped. Subscribe run.finished: match target_run_id, set state,
duration, consecutive_failures, est_duration_s (median of last 10). At failure_limit disable and call incidents.open
(kind 'schedule_paused') when the service exists. Publish schedule.fired. Every target must publish run.finished
(core.runs contract); fires still 'fired' after 24h are marked 'failed' reason 'no run.finished received'.

## Registry / API (/api/v1/schedules)
service 'schedules': upsert_for_target, list_for_target, pause_for_target. bundle_provider 'schedules' (order 55; target by name).
CRUD /schedules (invalid cron or < 1 min interval 422; filter ?target_type&target_id); POST /schedules/{id}/pause|resume|run-now
(run-now leaves next_run_at); GET /schedules/{id}/next?n=5; GET /schedules/{id}/fires; GET /targets (installed types).

## UI (section Workflows, path 'workflows/schedules')
List with enable toggle, next run, last state; fire history; form with CronInput and target picker from /targets.

## Acceptance
- [ ] '* * * * *' fires exactly once per minute with two racing workers; next in schedule timezone; auto-pause at limit.
- [ ] Both misfire policies; missing target recorded skipped; run.finished updates fire state.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
