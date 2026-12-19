# api_trino: API Trino layer: Trino client, query API, sqlsafe/fqn, tags, timeparse, comment tails, FakeTrino

| Field | Value |
| --- | --- |
| Wave | 0 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | no |
| Depends on | none |
| Depended on by | query_editor_api, query_editor, catalog_explorer_api, catalog_explorer, iceberg_metadata, cluster_overview, query_history, query_detail, jobs_api, jobs_ui, schedules, incidents, freshness, workload_classifier, cost_model, teams, gov_tags, lineage, usage, traffic_generator, obs_dashboard, pod_trino_spike, managed_mv_ui, notify_api, notify_ui, chargeback_ui, anomalies, catalogs_admin_api, catalogs_admin_ui, environments, autocomplete, gov_inventory, gov_owner_inference, settings, llm_gateway, pod_registry, sql_lint, nl2sql_context, connector_health, storage_growth, user_profile, auth, tuning_advisor |
| Sections | platform |

**Wishlist asks fulfilled:** Foundation for all asks; Starburst/Galaxy-style web console

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/core/trino.py`
- `api/console_api/core/sqlsafe.py`
- `api/console_api/core/tags.py`
- `api/console_api/core/timeparse.py`
- `api/console_api/core/comments.py`
- `api/console_api/core/query_api.py`
- `api/console_api/testing/trino.py`
- `api/tests_trino/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
The only path from Trino Console to Trino, the interactive query API, and the pure SQL helpers every feature uses.
Runs in parallel with api_core/api_events against the frozen contracts in docs/features/api_core.md.
Put tests in api/tests_trino/ (api_core owns api/tests/); pytest collects both.

## core/trino.py
Dataclasses Column(name, type); TrinoError(message, error_name, error_type, error_code, line, column);
QueryResult(query_id, state, columns, rows, error, stats, next_token, update_type, set_session: dict, reset_session: list).
`TrinoClient(base_url)`; `get_trino(base_url=None)` cached factory (default http://{trino_host}:{trino_port}).
`execute(sql, *, user=None, source='console', catalog=None, schema=None, client_tags=None, session=None, max_rows=None, timeout_s=None)`:
POST /v1/statement with X-Trino-User/Source/Catalog/Schema/Client-Tags (comma-joined)/Session; follow nextUri;
cancel remainder at max_rows; on timeout cancel and return error_name CONSOLE_TIMEOUT. SQL errors are returned in
.error, never raised; `execute_checked()` raises TrinoQueryError. Response headers X-Trino-Set-Session /
X-Trino-Clear-Session are surfaced in set_session/reset_session so multi-statement callers (jobs) can carry SET SESSION.
`start(sql, ...)` waits up to 2s and returns first page + opaque next_token (server map query_id -> nextUri, 10 min TTL);
`fetch_page(query_id, token, max_rows)`; `cancel(query_id)` (DELETE nextUri, else DELETE /v1/query/{id});
`get_query_info(query_id)` trimmed GET /v1/query/{id}; `rest_get(path)` for /v1/info and /v1/status with X-Trino-User.
Verified: /v1/node returns 404 on 484 (use system.runtime.nodes); /v1/status has heapUsed, heapAvailable, nonHeapUsed, processors, uptime.

## core/sqlsafe.py
validate_ident (^[A-Za-z_][A-Za-z0-9_$]*$ else ValueError); quote_ident; qualified(c,s,t); sql_literal(v);
parse_fqn(s) quote-aware 1-4 parts; meta_table(c,s,t,kind) with kind allowlist snapshots, history, files, partitions,
manifests, all_manifests, refs, properties, entries, metadata_log_entries.
**Canonical FQN (FROZEN):** `fqn(catalog, schema, table=None, column=None)` -> lowercase, unquoted, dot-joined;
`strip_meta_suffix(table)` -> ('t', 'snapshots') for 't$snapshots'; `split_fqn(s)` -> tuple. Every feature stores and
compares fqns produced by these helpers only.

## core/tags.py
source conventions: 'console-<feature_id>' for work on behalf of users/jobs; 'console-internal' for crawls and probes.
`console_tags(feature_id, **kv)` -> ['console', 'feature:<id>', 'k:v', ...] (job:<id>, run:<id>, dag:<id>, check:<id>, mv:<id>);
`parse_tags(list)` -> dict. Recognised external tags: team:<name>, app:<name>, job:<name>, prod.

## core/timeparse.py
parse_since('1h'|'24h'|'7d'|'30d'|ISO) -> aware datetime.

## core/comments.py (single COMMENT tail format, FROZEN)
Tail = ` [console:{json}]` at the end of a comment, JSON with sorted keys. `split_tail(comment)` -> (human_text, dict);
`merge_tail(comment, patch: dict, remove=())` -> new comment (human text preserved; None-valued keys removed);
`strip_tail(comment)`. Used by managed_mv (keys mv, last_refreshed), freshness (last_refreshed), gov_comment_sync
(owner, team, sensitivity, ...), bundle providers (strip).

## core/query_api.py (router mounted at /api/v1)
POST /query {sql, catalog?, schema?, source? (default console-ui), client_tags?, session?, max_rows? (1000, max 10000), env?}
-> {query_id, state, columns:[{name,type}], rows, next_token, stats:{elapsed_ms, rows}, error: null|{message, error_name, error_type, line, column}}.
Runs as current_user. SQL error = HTTP 200 with error. env other than settings.env resolves its URL via registry
service environments.trino_url(env) -> 400 if unavailable.
GET /query/{id}/results?token&max_rows; DELETE /query/{id}; GET /query/{id}/info.

## testing/trino.py
FakeTrino.when(regex, columns, rows | error) records `.calls` (sql, user, source, tags, session); same interface as TrinoClient.

## Acceptance
- [ ] POST /query 'SELECT 1 a' -> rows [[1]]; tpch.sf1.orders max_rows=100 pages via next_token; cancel on tpch.sf100.lineitem works.
- [ ] A syntax error returns error.line/column; timeout returns CONSOLE_TIMEOUT and the query is cancelled in Trino.
- [ ] SET SESSION in one execute surfaces set_session.
- [ ] fqn('Iceberg','Demo','T') == 'iceberg.demo.t'; strip_meta_suffix('t$snapshots') == ('t','snapshots').
- [ ] merge_tail('Orders [console:{"mv":true}]', {'owner':'a'}) keeps text and both keys; round trip is stable.
- [ ] sql_literal escapes o'brien; validate_ident rejects `a;b` and `a"b`.

## Tests
httpx MockTransport paging protocol, cancel, timeout; sqlsafe/fqn tables; comments; query API with FakeTrino.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
