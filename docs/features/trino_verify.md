# trino_verify: Scout: verify remaining Trino 484 behaviours and publish docs/trino-verified.md

| Field | Value |
| --- | --- |
| Wave | 0 |
| Model | haiku |
| Effort / impact | S / 4 |
| Low-hanging fruit | yes |
| Depends on | none |
| Depended on by | connector_spikes |
| Sections | platform |

**Wishlist asks fulfilled:** Use public Trino, latest version (484)

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `docs/trino-verified.md`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
One place later tasks cite for engine facts. Start the file with the facts already verified by the planner
(below), then verify the open items live (`docker exec trino-console-trino-1 trino --execute ...`), using
iceberg.scratch_trino_verify and dropping it afterwards. Each entry: statement, SQL run, result, date.

## Already verified (Dec 2026, trinodb/trino:484, Iceberg REST fixture)
CREATE OR REPLACE VIEW works (iceberg REST); information_schema.views.view_definition is populated;
ALTER TABLE .. ALTER COLUMN k SET DATA TYPE bigint (int -> bigint) works; ALTER TABLE .. RENAME TO works;
EXPLAIN (TYPE VALIDATE) accepts DROP TABLE and CTAS; EXPLAIN (TYPE IO, FORMAT JSON) on CTAS/INSERT returns
inputTableColumnInfos + outputTable, on DELETE no outputTable; checksum() returns varbinary; bitwise_xor_agg and
bitwise_and(from_big_endian_64(xxhash64(...)), 255) work; jmx querymanager has columns like
"failedqueries.oneminute.count", "completedqueries.oneminute.count", "queuedqueries", "runningqueries";
java.lang:type=memory heapmemoryusage is a varchar CompositeData (parse used=/max=) -> prefer /v1/status heapUsed/heapAvailable;
/v1/node returns 404; http-event-listener properties: connect-backoff-base, connect-http-headers, connect-http-method,
connect-ingest-uri, connect-max-delay, connect-retry-count, connect-retry-delay, log-completed, log-created, log-split;
plugins present include ai-functions, delta-lake, lakehouse, duckdb, kafka, openlineage, opa, ranger,
resource-group-managers, session-property-managers, ldap-group-provider; failed-analysis INSERT events have no ioMetadata.output.
Previously verified by the scout: native MVs unsupported on Iceberg REST; ALTER CATALOG SET PROPERTIES, CREATE OR REPLACE
CATALOG, SHOW CREATE CATALOG unsupported; ${ENV:X} fails when unset; CREATE BRANCH unsupported; /metrics 401.

## Verify now
1. MERGE INTO iceberg from a postgresql/memory source (memory catalog stand-in) with UPDATE + INSERT.
2. Output columns of ALTER TABLE EXECUTE optimize / expire_snapshots / remove_orphan_files; the min-retention error text;
   session properties iceberg.expire_snapshots_min_retention / iceberg.remove_orphan_files_min_retention names.
3. queryType reported for ALTER TABLE EXECUTE and COMMENT (use scripts/dev/capture_events.sh if api is absent).
4. Does COMMENT ON TABLE create a new $snapshots row on Iceberg? (affects freshness).
5. $snapshots.operation values after INSERT, DELETE, optimize, expire.
6. system.runtime.nodes columns; system.runtime.queries columns.
7. CREATE FUNCTION in memory catalog (inline SQL routine) and in iceberg (expected unsupported).
8. Kafka connector table-description dir property name; openlineage listener property keys
   (unzip the plugin jars from /usr/lib/trino/plugin/openlineage via docker cp + python zipfile).
9. resource-group-managers db-backed property names (resource-groups.configuration-manager=db, resource-groups.config-db-url).

## Acceptance
- [ ] docs/trino-verified.md lists every item with SQL + observed result; scratch objects dropped.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
