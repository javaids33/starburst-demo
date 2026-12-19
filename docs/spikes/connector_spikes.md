# Connector spikes (Trino 484)

Verified live on `trino-console-trino-1`. Throwaway catalogs and containers were dropped afterwards (`SHOW CATALOGS` = iceberg, jmx, memory, postgres, system, tpcds, tpch; no `spike_*` prefixes left in MinIO; the temporary `spike-ollama` and `spike-trino-ol` containers are stopped).

## 1. ai-functions plugin: WORKS (with caveats)

Plugin jar: `/usr/lib/trino/plugin/ai-functions/trino-ai-functions-484.jar`. Connector name `ai`.

Properties (read from AiConfig/OpenAiConfig/AnthropicConfig classes):

| Key | Notes |
| --- | --- |
| `ai.provider` | `openai` or `anthropic` |
| `ai.model` | required default model |
| `ai.analyze-sentiment.model`, `ai.classify.model`, `ai.extract.model`, `ai.fix-grammar.model`, `ai.generate.model`, `ai.mask.model`, `ai.translate.model` | per-function overrides |
| `ai.openai.endpoint`, `ai.openai.api-key` | any OpenAI-compatible server (Ollama works) |
| `ai.anthropic.endpoint`, `ai.anthropic.api-key` | |

Setup used (Ollama container `docker run --network trino-console_default --name spike-ollama ollama/ollama`, `ollama pull qwen2.5:0.5b` and `qwen2.5:3b`):

```sql
CREATE CATALOG ai USING ai WITH (
  "ai.provider"='openai', "ai.model"='qwen2.5:3b',
  "ai.openai.endpoint"='http://spike-ollama:11434', "ai.openai.api-key"='ollama');
```

Functions (`SHOW FUNCTIONS FROM ai.ai`): `ai_analyze_sentiment(varchar)`, `ai_classify(varchar, array(varchar))`, `ai_extract(varchar, array(varchar)) -> map(varchar,varchar)`, `ai_fix_grammar`, `ai_gen(varchar)`, `ai_mask(varchar, array(varchar))`, `ai_translate(varchar, varchar)`. They live in schema `ai.ai`: call `ai.ai.ai_gen(...)` or `SET PATH ai.ai` first.

Results (qwen2.5:0.5b unless noted):

| SQL | Result | Latency |
| --- | --- | --- |
| `SELECT ai.ai.ai_analyze_sentiment('I love this product, it is great')` | `positive` | ~1.2-1.7 s incl. CLI start |
| `SELECT ai.ai.ai_gen('Reply with only a SQL query that returns the number 1')` (3b) | `SELECT 1` | 1.8 s |
| `SELECT ai.ai.ai_extract('John Smith lives in Paris', ARRAY['name','city'])` (3b) | `{city=Paris, name=John Smith}` | 3.8 s |
| `SELECT ai.ai.ai_mask('Call John at 555-1234', ARRAY['name','phone'])` | `[masked]` (0.5b is poor) | ~1.5 s |
| `SELECT ai.ai.ai_translate('hello','es')` | `Hola` plus extra text | ~1.5 s |
| `SELECT ai.ai.ai_classify('The server crashed with OOM', ARRAY['bug','feature'])` | `Failed to parse AI response` on 0.5b and 3b | ~1.5-5 s |
| `SELECT name, ai.ai.ai_analyze_sentiment(name) FROM tpch.tiny.nation LIMIT 5` | works row by row | 1.5 s |

Conclusions:
- NL-to-SQL is feasible with `ai_gen` as a thin wrapper, but small local models need a strict prompt; quality is a model issue, not a plumbing one. `ai_classify` and `ai_extract` depend on the model emitting strict JSON; small models fail with `Failed to parse AI response`.
- Cost and risk: one HTTP call per row per function (no batching or caching), so an unbounded scan against a paid provider is an unbounded bill. Data in the prompt leaves the cluster. Keep it optional, admin-created, with `LIMIT` guards. The API key is a catalog property (not in `SHOW CATALOGS` output but present in the catalog store), so treat it as a secret.
- Recommendation for marquez/other features: NL to SQL in the UI should call the model from the API (Anthropic/Ollama) instead of per-row Trino functions; use the `ai` catalog only as an optional power-user feature.
- Added `deploy/trino/catalog-optional/ai.properties` (not mounted by default).

## 2. Databricks / Unity: no Unity metastore in 484; "push work" is NOT a Java connector task

Findings:
- `delta-lake` metastore types in 484 (`hive.metastore`): thrift (default), `file`, `glue`. There is **no Unity Catalog metastore type** (no `unity` class or keys in delta-lake, lakehouse, hive or metastore jars). `delta` also has no REST catalog option. Unity Catalog's Iceberg REST endpoint is read through the **iceberg** connector (`iceberg.catalog.type=rest`, `iceberg.rest-catalog.uri=https://<workspace>/api/2.1/unity-catalog/iceberg`, OAuth/token properties), which needs a Databricks workspace to verify (not available here).
- Delta on S3 is readable and writable. Verified with a MinIO stand-in:

```sql
CREATE CATALOG delta_spike USING delta_lake WITH (
  "hive.metastore"='file', "hive.metastore.catalog.dir"='s3://warehouse/spike_delta/',
  "fs.native-s3.enabled"='true', "s3.endpoint"='http://minio:9000', "s3.region"='us-east-1',
  "s3.path-style-access"='true', "s3.aws-access-key"='admin', "s3.aws-secret-key"='password',
  "delta.register-table-procedure.enabled"='true');
CREATE SCHEMA delta_spike.s WITH (location='s3://warehouse/spike_delta/s');
CREATE TABLE delta_spike.s.t AS SELECT nationkey, name, regionkey FROM tpch.tiny.nation;  -- 25 rows
SELECT count(*) FROM delta_spike.s.t;                      -- 25
SELECT version, operation FROM delta_spike.s."t$history";  -- 0, CREATE TABLE AS SELECT
UPDATE delta_spike.s.t SET name = upper(name) WHERE nationkey = 1;   -- works
CALL delta_spike.system.register_table('s','t_ext','s3://warehouse/spike_delta/s/t-<id>');
SELECT count(*) FROM delta_spike.s.t_ext;                  -- 25 (external Delta table registered by location)
```
  Without `delta.register-table-procedure.enabled=true`, register_table fails with "register_table procedure is disabled".
- `lakehouse` connector also works with the file metastore: `CREATE TABLE lh_spike.s.d WITH (type='DELTA') AS ...` and `type='ICEBERG'` both created and read (5 rows each).
- A real Databricks Unity table's Delta files are readable this way only with S3/ADLS credentials to the managed storage location (Unity vends them per-table; Trino cannot request them), plus a metastore that knows the tables (file metastore + register_table by path).

Conclusion on "push work to Databricks serverless SQL":
- A Trino Java connector is not required and would be deferred (large effort; no pushdown story for DDL/DML).
- Implement it as a `repl_jobs` / job **source type** in the API calling `databricks-sql-connector` (PyPI `databricks-sql-connector` 4.11.0 downloadable here; pure Python wheel) or the SQL Statement Execution REST API (`POST /api/2.0/sql/statements` with a warehouse id and PAT/OAuth token). The job runs the SQL on the serverless warehouse and optionally lands results to Iceberg via Trino or reads Delta data on S3. Needs: host, http_path (warehouse), token stored as a secret; no extra Docker service. Verifying it needs a Databricks workspace; not testable offline.
- Read-side federation: either the iceberg connector against the Unity Iceberg REST endpoint, or the `delta_lake` connector on the external location with `register_table`.

## 3. OpenLineage event listener keys (for marquez_lineage)

Verified on a throwaway `trinodb/trino:484` container (`spike-trino-ol`, stopped) with the listener file mounted at `/etc/trino/event-listener.properties`. Plugin loaded as `openlineage`; `event-listener.name=openlineage`.

| Key | Default | Notes |
| --- | --- | --- |
| `event-listener.name` | | `openlineage` |
| `openlineage-event-listener.transport.type` | `CONSOLE` | `CONSOLE` or `HTTP` |
| `openlineage-event-listener.transport.url` | | HTTP: base URL, e.g. `http://marquez:5000` |
| `openlineage-event-listener.transport.endpoint` | OpenLineage client default `/api/v1/lineage` | HTTP |
| `openlineage-event-listener.transport.api-key` | | HTTP bearer token |
| `openlineage-event-listener.transport.headers` | | `Header-1: v1, Header-2: v2` |
| `openlineage-event-listener.transport.url-params` | | `p1: v1, p2: v2` |
| `openlineage-event-listener.transport.timeout` | | duration |
| `openlineage-event-listener.transport.compression` | | enum (HTTP body) |
| `openlineage-event-listener.namespace` | (derived from trino.uri) | job namespace override |
| `openlineage-event-listener.trino.uri` | | used for namespace rendering |
| `openlineage-event-listener.trino.include-query-types` | `ALTER_TABLE_EXECUTE, DELETE, INSERT, MERGE, UPDATE, DATA_DEFINITION` | **plain SELECT emits no event** by default; CTAS/INSERT do |
| `openlineage-event-listener.job.name-format` | `$QUERY_ID` | variables: `$QUERY_ID`, `$SOURCE`, `$CLIENT_IP`, `$USER` |
| `openlineage-event-listener.disabled-facets` | none | `TRINO_METADATA`, `TRINO_QUERY_STATISTICS`, `TRINO_QUERY_CONTEXT` |

Sample listener file:

```
event-listener.name=openlineage
openlineage-event-listener.transport.type=HTTP
openlineage-event-listener.transport.url=http://marquez:5000
openlineage-event-listener.namespace=console
```

Verified output (CONSOLE): `CREATE TABLE memory.default.x AS SELECT ...` produced a `START` and a `COMPLETE` RunEvent (schema OpenLineage 2-0-2), job `{namespace: "console", name: <queryId>}` with `sql` and `jobType` facets, run facets `trino_metadata` (query_id), `trino_query_context` (user, source, environment, query_type) and `processing_engine` (trino 484). HTTP transport to Marquez was not run (no Marquez here); the keys are taken from the plugin config classes.

Integration notes: the Trino Console Trino mounts the listener config through the infra_ops conf.d/listeners convention, so marquez_lineage should add a second listener file rather than edit `http-event-listener.properties`. Internal Trino Console queries (source `console-internal`) would also be emitted; set a sensible namespace and consider filtering on the Marquez side.
