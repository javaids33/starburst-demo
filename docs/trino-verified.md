# Trino 484 verified behaviours

Engine facts that later tasks cite. Every entry records the statement, the SQL or probe that was run, the observed result and the date.

- Engine: `trinodb/trino:484` (container `trino-console-trino-1`), coordinator with the `iceberg`, `memory`, `postgres`, `jmx`, `kafka`, `openlineage`, `resource-group-managers` plugins available.
- Iceberg catalog: Iceberg REST fixture (`http://iceberg-rest:8181`).
- Scratch objects: `iceberg.scratch_trino_verify` and `memory.scratch_trino_verify`. Both were dropped after the checks.
- Date of the live checks: 2026-12-19 UTC (Trino clock).

## Already verified by the planner (Dec 2026)

| Statement | Result |
| --- | --- |
| `CREATE OR REPLACE VIEW` works on the Iceberg REST catalog | works |
| `information_schema.views.view_definition` is populated | populated |
| `ALTER TABLE .. ALTER COLUMN k SET DATA TYPE bigint` (int -> bigint) | works |
| `ALTER TABLE .. RENAME TO` | works |
| `EXPLAIN (TYPE VALIDATE)` accepts `DROP TABLE` and `CREATE TABLE AS` | accepted |
| `EXPLAIN (TYPE IO, FORMAT JSON)` on CTAS / INSERT | returns `inputTableColumnInfos` and `outputTable`; on DELETE there is no `outputTable` |
| `checksum()` | returns `varbinary` |
| `bitwise_xor_agg`, `bitwise_and(from_big_endian_64(xxhash64(...)), 255)` | work |
| `jmx` querymanager columns | include `"failedqueries.oneminute.count"`, `"completedqueries.oneminute.count"`, `"queuedqueries"`, `"runningqueries"` |
| `java.lang:type=memory` `heapmemoryusage` | a varchar CompositeData string (parse `used=` / `max=`); prefer `/v1/status` `heapUsed` / `heapAvailable` |
| `/v1/node` | 404 |
| `http-event-listener` properties | `connect-backoff-base`, `connect-http-headers`, `connect-http-method`, `connect-ingest-uri`, `connect-max-delay`, `connect-retry-count`, `connect-retry-delay`, `log-completed`, `log-created`, `log-split` |
| Plugins present | `ai-functions`, `delta-lake`, `lakehouse`, `duckdb`, `kafka`, `openlineage`, `opa`, `ranger`, `resource-group-managers`, `session-property-managers`, `ldap-group-provider` |
| Failed-analysis INSERT events | no `ioMetadata.output` (ingest parses the target); runtime failures keep it |

## Previously verified by the scout

| Statement | Result |
| --- | --- |
| Native materialized views on Iceberg REST | unsupported |
| `ALTER CATALOG .. SET PROPERTIES`, `CREATE OR REPLACE CATALOG`, `SHOW CREATE CATALOG` | unsupported |
| `${ENV:X}` in config with `X` unset | fails |
| `CREATE BRANCH` on Iceberg | unsupported |
| `/metrics` | 401 without auth |

## Verified in this task

### 1. MERGE INTO an Iceberg table from a memory-catalog source (UPDATE + INSERT)

SQL:

```sql
CREATE TABLE iceberg.scratch_trino_verify.tgt (id bigint, v varchar);
INSERT INTO iceberg.scratch_trino_verify.tgt VALUES (1,'old'),(2,'keep');
CREATE TABLE memory.scratch_trino_verify.src (id bigint, v varchar);
INSERT INTO memory.scratch_trino_verify.src VALUES (1,'new'),(3,'added');
MERGE INTO iceberg.scratch_trino_verify.tgt t
USING memory.scratch_trino_verify.src s ON t.id = s.id
WHEN MATCHED THEN UPDATE SET v = s.v
WHEN NOT MATCHED THEN INSERT (id, v) VALUES (s.id, s.v);
SELECT * FROM iceberg.scratch_trino_verify.tgt ORDER BY id;
```

Result: `MERGE: 2 rows`; the table then holds `(1,'new')`, `(2,'keep')`, `(3,'added')`. MERGE with a cross-catalog source works. The `$snapshots` operation for the merge was `overwrite`.

### 2. Output columns of ALTER TABLE EXECUTE and retention errors

`optimize`:

```sql
ALTER TABLE iceberg.scratch_trino_verify.tgt EXECUTE optimize;
```

Result columns: `rewritten_data_files_count`, `removed_delete_files_count`, `added_data_files_count` (single row, values `2`, `2`, `1` on the test table).

`expire_snapshots`:

```sql
ALTER TABLE iceberg.scratch_trino_verify.tgt EXECUTE expire_snapshots(retention_threshold => '0s');
```

Result without a session override: `Retention specified (0.00s) is shorter than the minimum retention configured in the system (7.00d). Minimum retention can be changed with iceberg.expire-snapshots.min-retention configuration property or iceberg.expire_snapshots_min_retention session property`. With the session property set in the same CLI call (`SET SESSION iceberg.expire_snapshots_min_retention = '0s'; ALTER TABLE ... EXECUTE expire_snapshots(retention_threshold => '0s')`) it succeeds and returns no result columns; the `$snapshots` table dropped to a single `replace` snapshot.

`remove_orphan_files`:

```sql
SET SESSION iceberg.remove_orphan_files_min_retention = '0s';
ALTER TABLE iceberg.scratch_trino_verify.tgt EXECUTE remove_orphan_files(retention_threshold => '0s');
```

Result columns: `processed_manifests_count`, `active_files_count`, `scanned_files_count`, `deleted_files_count`, `deleted_bytes`. Without the override the error text is `Retention specified (...) is shorter than the minimum retention configured in the system (7.00d). Minimum retention can be changed with iceberg.remove-orphan-files.min-retention configuration property or iceberg.remove_orphan_files_min_retention session property`.

Session properties (from `SHOW SESSION LIKE 'iceberg.%retention%'`):

- `iceberg.expire_snapshots_min_retention`, default `7.00d`, "Minimal retention period for expire_snapshot procedure"
- `iceberg.remove_orphan_files_min_retention`, default `7.00d`, "Minimal retention period for remove_orphan_files procedure"

Catalog config property names (from the error text): `iceberg.expire-snapshots.min-retention` and `iceberg.remove-orphan-files.min-retention`.

### 3. queryType reported for ALTER TABLE EXECUTE and COMMENT

`scripts/dev/capture_events.sh` does not exist in this checkout and `api/` is not built yet, so the HTTP event listener could not be captured. Trino's REST query info (`GET /v1/query/{queryId}`) exposes the same `queryType` enum the event listener uses, so it was read there instead. This is an inference that the listener matches; the listener itself was not observed. Probe: `POST /v1/statement` with user `trino_verify`, poll to completion, then read `queryType`.

| Statement | queryType | state |
| --- | --- | --- |
| `COMMENT ON TABLE iceberg.scratch_trino_verify.tgt IS 'x2'` | `DATA_DEFINITION` | FINISHED |
| `ALTER TABLE .. EXECUTE optimize` | `ALTER_TABLE_EXECUTE` | FINISHED |
| `ALTER TABLE .. EXECUTE expire_snapshots(retention_threshold => '0s')` (no override) | `ALTER_TABLE_EXECUTE` | FAILED (retention error) |
| `ALTER TABLE .. ADD COLUMN extra integer` | `DATA_DEFINITION` | FINISHED |
| `SELECT 1` | `SELECT` | FINISHED |

### 4. Does COMMENT ON TABLE create a new `$snapshots` row on Iceberg?

No. Before the comment, `tgt$snapshots` had 4 rows; after `COMMENT ON TABLE .. IS 'verify comment'` it still had 4 rows and the operations list was unchanged (`append`, `append`, `overwrite`, `delete`). COMMENT does not affect freshness.

### 5. `$snapshots.operation` values

Observed on `iceberg.scratch_trino_verify.tgt` (ordered by `committed_at`). The full sequence after the steps below was `append`, `append`, `overwrite`, `delete`, `replace`:

| Action | operation |
| --- | --- |
| `INSERT` (2 rows) and the earlier append from the same setup | `append` (the two early `append` rows; the setup did not isolate which statement produced the second one) |
| `MERGE` (UPDATE + INSERT) | `overwrite` |
| `DELETE WHERE id = 2` | `delete` |
| `ALTER TABLE .. EXECUTE optimize` | `replace` |
| `ALTER TABLE .. EXECUTE expire_snapshots` / `remove_orphan_files` | no new snapshot is added; `expire_snapshots` removes older snapshots (only `replace` remained) |

`COMMENT ON TABLE` did not add a snapshot (see item 4). `ALTER TABLE .. ADD COLUMN` was run as a probe in item 3 but its snapshot effect was not checked.

### 6. `system.runtime.nodes` and `system.runtime.queries` columns

`system.runtime.nodes`: `node_id` varchar, `http_uri` varchar, `node_version` varchar, `coordinator` boolean, `state` varchar. Live value: node_version `484`, coordinator `true`.

`system.runtime.queries`: `query_id` varchar, `state` varchar, `user` varchar, `source` varchar, `query` varchar, `resource_group_id` array(varchar), `queued_time_ms` bigint, `analysis_time_ms` bigint, `planning_time_ms` bigint, `created` timestamp(3) with time zone, `started` timestamp(3) with time zone, `last_heartbeat` timestamp(3) with time zone, `end` timestamp(3) with time zone, `error_type` varchar, `error_code` varchar.

### 7. CREATE FUNCTION (inline SQL routine)

```sql
CREATE FUNCTION memory.scratch_trino_verify.add_one(x integer) RETURNS integer RETURN x + 1;
SELECT memory.scratch_trino_verify.add_one(4);  -- 5
CREATE FUNCTION iceberg.scratch_trino_verify.add_one(x integer) RETURNS integer RETURN x + 1;
```

Result: memory catalog creates the function and it returns `5`. Iceberg: `This connector does not support creating functions`. Inline routines work only on the memory catalog.

### 8. Kafka table-description property and OpenLineage listener keys

Read from the plugin jars (`docker cp` out of the container, class-file string scan with `zipfile`).

Kafka (`/usr/lib/trino/plugin/kafka/trino-kafka-484.jar`):

- `kafka.table-description-dir` (FileTableDescriptionSupplierConfig)
- `kafka.table-description-supplier` (KafkaConfig; the value `FILE` selects the file supplier)

OpenLineage (`/usr/lib/trino/plugin/openlineage/trino-openlineage-484.jar`):

- `openlineage-event-listener.trino.uri`
- `openlineage-event-listener.trino.include-query-types`
- `openlineage-event-listener.disabled-facets`
- `openlineage-event-listener.namespace`
- `openlineage-event-listener.job.name-format`
- `openlineage-event-listener.transport.type`
- HTTP transport: `openlineage-event-listener.transport.url`, `.endpoint`, `.api-key`, `.timeout`, `.headers`, `.url-params`, `.compression`

The listener itself is registered with `event-listener.config-files=` in `config.properties`, as the shared stack does for the http listener.

### 9. resource-group-managers db-backed properties

Read from `trino-resource-group-managers-484.jar` and `trino-main` (`io.trino_trino-main-484.jar`):

- `resource-groups.configuration-manager` (InternalResourceGroupManager, in trino-main). The DB manager's name is `db` (`DbResourceGroupConfigurationManagerFactory.getName()`). The file manager's name is `file`.
- `resource-groups.config-db-url` (DbResourceGroupConfig)
- `resource-groups.config-db-user`, `resource-groups.config-db-password`
- `resource-groups.refresh-interval`, `resource-groups.max-refresh-interval`
- `resource-groups.exact-match-selector-enabled`, `resource-groups.db-migrations-enabled`
- File manager (for comparison): `resource-groups.config-file`

So a db-backed setup is `resource-groups.configuration-manager=db` with `resource-groups.config-db-url=...`. Not exercised live (no resource group DB is configured on the shared stack).

## Acceptance

- [x] Every item 1 to 9 has the SQL run and the observed result above.
- [x] Scratch objects dropped: `iceberg.scratch_trino_verify` and `memory.scratch_trino_verify` no longer appear in `SHOW SCHEMAS`.
