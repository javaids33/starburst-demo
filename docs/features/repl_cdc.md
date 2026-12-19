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

- `api/console_api/features/repl_cdc/`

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

## Implementation notes (repl_cdc)

- **Code**: `api/console_api/features/repl_cdc/` has `sqlgen.py` (pure SQL), `engine.py` (batch, lock, setup, lag, and the
  exactly-once reasoning in its docstring), `connect.py` (Kafka Connect REST and slot cleanup), `service.py`, `router.py`,
  `worker.py` and `config.py` (environment variables).
- **Topic reading**: the kafka catalog (default name `repl_cdc`, from `CONSOLE_CDC_KAFKA_CATALOG`) is created or extended
  through `catalogs_admin` with `kafka.table-names` set to the jobs' topics and `kafka.hide-internal-columns=false`.
  The batch reads only the internal columns `_partition_id`, `_partition_offset`, `_message` and `_key`, and decodes the
  Debezium JSON in SQL, casting each value to the target column type. Because of this, a topic needs no
  table-description file. The infra mount is still passed as `kafka.table-description-dir`. Verified on Trino 484: a topic
  `a.b.c` without a description file is exposed as `"default"."a.b.c"`, and a topic `a.b` is exposed as `"a"."b"`.
  A missing description directory is accepted.
- **Connector per job**: the job gets `console-cdc-<id>-<created epoch>`, with slot and publication `console_cdc_<id>_<created epoch>`. The
  epoch matters because Connect keeps source offsets per connector name, and a reset Trino Console DB reuses job ids. The connector uses
  `time.precision.mode=connect` and `decimal.handling.mode=string`. If a connector that already produces the topic
  exists, it is reused instead, for example the infra `shop-pg-cdc` for `shop.public.*`. Deleting a job (admin only)
  deletes the connector this feature created and drops its replication slot and publication, because an orphaned slot
  pins WAL.
- **Exactly once**: the job takes `pg_try_advisory_lock(7203, job_id)`. The probe closes the window
  `(stored, upper]` for each partition. The batch keeps the latest event per key by offset and MERGEs it. The offsets
  advance only after the MERGE returns, using a monotonic `GREATEST` upsert. The replay window is one batch: a crash
  between the Iceberg commit and the offset write re-reads `(stored, upper']` with `upper' >= upper`. Since the newest
  event per key wins, the result converges with no loss and no duplicates. Run rows left `running` by a crash are
  closed as failed when the worker restarts, and each of those runs publishes one `run.finished`.
- **Runs**: only polls that find pending messages are runs. Each run gets a row in `repl_cdc_runs` and
  `runs.finish(target_type='cdc', outputs=[target_fqn])`. Setup problems are stored in `last_error` without creating a
  run, and use exponential backoff from 10s up to 300s. Examples: Connect down when the `cdc` profile is off, or a
  missing catalog.
- **Additive beyond the contract**: job columns `register_connector`, `connector_name`, `connector_config` (non-secret
  overrides only), `last_error`, `last_batch_at` and `created_by`; the table `repl_cdc_runs`; and the endpoints
  `GET /jobs/{id}/runs`, `POST /jobs/{id}/poll` (one tick now) and `POST /jobs/{id}/reset-offsets` (admin).
- **Limits**: truncate events are ignored. A topic that is deleted and recreated needs `reset-offsets`. Decimals encoded
  by Debezium's default `precise` mode (base64) are not decoded; connectors this feature registers use `string`.
  Timestamps without a time zone have millisecond precision (`connect` mode).
