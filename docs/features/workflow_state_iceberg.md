# workflow_state_iceberg: Workflow definitions and run history mirrored into Iceberg (portable, time-travel)

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | L / 4 |
| Low-hanging fruit | no |
| Depends on | [jobs_api](jobs_api.md), [dags](dags.md), [managed_mv_api](managed_mv_api.md) |
| Depended on by | workflow_history_ui |
| Sections | Workflows |

**Wishlist asks fulfilled:** Workflow state that lives with the data, not on one cluster

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/workflow_state_iceberg/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Iceberg
Schema iceberg.console_meta: workflow_definitions(workflow_id, workflow_type, version, name, definition_json, author, created_at, content_hash, cluster_id);
workflow_runs(run_id, workflow_id, workflow_type, version, state, trigger, started_at, finished_at, node_states_json, cluster_id) partitioned by day(started_at).
## Sync worker (30s)
New rows of jobs_versions, dags_versions, managed_mv_defs, jobs_runs_v, dags_runs_v via watermarks (workflow_state_iceberg_watermarks); MERGE on
content_hash / run_id (never duplicates). Definitions reference jobs by name (bundle rules). cluster_id = settings.env.
## API (/api/v1/workflow_state_iceberg)
POST /import?cluster_id (admin): load definitions via jobs/dags services; identical content_hash skipped; conflicts reported.
GET /history/{workflow_id}?as_of=<ts> (FOR TIMESTAMP AS OF); POST /restore {workflow_id, version} (new local version); POST /maintain (optimize).
## Acceptance
- [ ] Job edit appears in Iceberg within 60s; AS OF returns old version; import into a wiped DB restores identical hashes; restart no duplicates; restore creates a version.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
