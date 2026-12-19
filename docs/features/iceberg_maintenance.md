# iceberg_maintenance: Built-in Iceberg maintenance policies (optimize, expire, orphans) as scheduled jobs

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | [jobs_api](jobs_api.md), [schedules](schedules.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Data |

**Wishlist asks fulfilled:** Self-service workflows; Iceberg metadata UI

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/iceberg_maintenance/`
- `ui/src/features/iceberg_maintenance/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
iceberg_maintenance_policies(id, table_fqn unique, optimize_cron, expire_cron, orphan_cron, retention_days default 7, enabled, job_ids jsonb, schedule_ids jsonb);
iceberg_maintenance_results(id, policy_id, action, run_id, result jsonb, ts).
## Logic
Creating a policy creates generated jobs via jobs.create_job (generated_by 'iceberg_maintenance'; statements ALTER TABLE x EXECUTE optimize /
expire_snapshots(retention_threshold => 'Nd') / remove_orphan_files(...)) and schedules via schedules.upsert_for_target('job', ...).
retention_days < 7 -> 422 unless admin, then the job version's `session` gets iceberg.expire_snapshots_min_retention / iceberg.remove_orphan_files_min_retention
(names per docs/trino-verified.md). run.finished -> store counts from the run's statement results. Disable pauses schedules.
## API / UI
CRUD /policies; GET /results?table. registerTableTab 'Maintenance policy' (iceberg); list page 'data/maintenance'.
## Acceptance
- [ ] Policy on iceberg.demo.t creates job + schedule; < 7d rejected for non-admin; optimize counts stored; disable pauses.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
