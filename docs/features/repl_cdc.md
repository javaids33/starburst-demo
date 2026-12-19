# repl_cdc: Log-based CDC replication worker (Kafka topic -> Iceberg MERGE, offsets after commit)

| Field | Value |
| --- | --- |
| Wave | 5 |
| Model | opus |
| Effort / impact | L / 3 |
| Low-hanging fruit | no |
| Depends on | [repl_jobs](repl_jobs.md), [repl_cdc_infra](repl_cdc_infra.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Managed, incremental replication from other warehouses into Iceberg

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/repl_cdc/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Feature repl_cdc
Registration: kafka catalog via catalogs_admin (topic descriptions in the mounted dir from repl_cdc_infra); Debezium connector per job via Connect REST.
repl_cdc_jobs(id, name, source_table, topic, target_fqn, pk_columns text[], enabled); repl_cdc_offsets(job_id, partition int, offset bigint, PK(job_id, partition)).
Worker 10s per job (advisory lock): read rows with (_partition_id, _partition_offset) > stored offsets, dedupe to the latest per key by offset,
MERGE INTO target: WHEN MATCHED AND op='d' THEN DELETE; WHEN MATCHED THEN UPDATE; WHEN NOT MATCHED AND op <> 'd' THEN INSERT.
Store offsets only after the MERGE commits. Exactly-once = idempotent MERGE on PK + offset-after-commit; document the reasoning and the replay window.
Each batch run calls core.runs.finish(target_type='cdc', outputs=[target_fqn]).
## Endpoints
CRUD /jobs; GET /jobs/{id}/lag.
## Acceptance
- [ ] Insert/update/delete in src-postgres appear in Iceberg within 30s; worker restart neither duplicates nor loses; topic table queryable; profile off by default.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
