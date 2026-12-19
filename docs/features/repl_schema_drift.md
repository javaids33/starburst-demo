# repl_schema_drift: Replication schema drift detection and evolution

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | sonnet |
| Effort / impact | M / 3 |
| Low-hanging fruit | no |
| Depends on | [repl_jobs](repl_jobs.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Managed, incremental replication from other warehouses into Iceberg

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/repl_schema_drift/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
repl_schema_drift_policies(job_id pk, on_add ('auto'|'pause') 'auto', on_drop ('keep'|'pause') 'keep', on_type_change ('widen'|'pause') 'pause');
repl_schema_drift_events(id, job_id, detected_at, change jsonb {before, after, diff}, action_taken).
## Service 'repl_schema_drift'
check(job_id) -> {status ok|evolved|paused, changes} (repl_jobs calls it before each run): compare source/target information_schema.columns;
added -> ALTER TABLE target ADD COLUMN; dropped stay; widening (integer->bigint verified, real->double, varchar(n)->wider) via ALTER COLUMN SET DATA TYPE
where Iceberg allows; else pause via POST /api/v1/repl_jobs/jobs/{id}/pause.
## API
POST /check {job_id}; GET /events; GET/PUT /policies/{job_id}.
## Acceptance
- [ ] Added source column added to target; incompatible type change pauses; events hold before/after; unit tests with mocked information_schema.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
