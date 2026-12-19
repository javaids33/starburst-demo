# catalogs_admin: federation health on the Admin catalogs page (wave 9 addition)

**Persona need:** the platform engineer with many federated JDBC sources wants the catalogs list to show which sources are
healthy and which are being pulled hard (pushdown not happening), not just drift and version.

**Owns paths:** `api/console_api/features/catalogs_admin/` (new `health.py`, route `GET /api/v1/catalogs_admin/health`),
`ui/src/features/catalogs_admin/` (list page columns, `useCatalogHealth`), `api/tests_acceptance/test_s9_catalogs_admin_health.py`.

## API
`GET /health?minutes=60` returns `{minutes, items: {<catalog>: {probe_ok, probe_ts, latency_ms, failure_rate, p95_wall_s,
queries, bytes_pulled, pushdown_suspect}}}`. Probe, failure rate and p95 come from `connector_health.service.catalog_overview`
(optional: fields stay null when it is absent). `queries` and `bytes_pulled` aggregate `query_events_completed`
(`physical_input_bytes`, non-internal) per catalog over the window. `pushdown_suspect` mirrors tuning_advisor rule R6: a JDBC
connector with >= 3 queries and >= 1 GB pulled.

## UI
The list gains Probe, Fail 60m, p95 and "Pulled from source (60m)" columns. The pull cell links to query history
(`/insights/queries?since=1h&text=<catalog>.`, a SQL text match since the events API has no catalog filter) and shows a
`pushdown?` badge when suspect. Health failures degrade to dashes.
