# api_core: API framework: app, DB, migrations, topo loader, bus, registry, bundles, runs, auth deps, test DB kit

| Field | Value |
| --- | --- |
| Wave | 0 |
| Model | opus |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | none |
| Depended on by | query_editor_api, query_editor, catalog_explorer_api, catalog_explorer, iceberg_metadata, cluster_overview, query_history, query_detail, jobs_api, jobs_ui, schedules, incidents, freshness, workload_classifier, cost_model, teams, gov_tags, lineage, usage, traffic_generator, obs_dashboard, pod_trino_spike, managed_mv_ui, notify_api, notify_ui, chargeback_ui, anomalies, catalogs_admin_api, catalogs_admin_ui, environments, autocomplete, gov_inventory, gov_owner_inference, settings, llm_gateway, pod_registry, sql_lint, nl2sql_context, connector_health, storage_growth, user_profile, auth, tuning_advisor |
| Sections | platform |

**Wishlist asks fulfilled:** Foundation for all asks

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/pyproject.toml`
- `api/Dockerfile`
- `api/console_api/__init__.py`
- `api/console_api/main.py`
- `api/console_api/core/__init__.py`
- `api/console_api/core/settings.py`
- `api/console_api/core/db.py`
- `api/console_api/core/migrations.py`
- `api/console_api/core/migrations/000_core.sql`
- `api/console_api/core/feature.py`
- `api/console_api/core/loader.py`
- `api/console_api/core/context.py`
- `api/console_api/core/deps.py`
- `api/console_api/core/bus.py`
- `api/console_api/core/registry.py`
- `api/console_api/core/bundles.py`
- `api/console_api/core/runs.py`
- `api/console_api/core/core_api.py`
- `api/console_api/testing/__init__.py`
- `api/console_api/testing/db.py`
- `api/console_api/testing/pytest_plugin.py`
- `api/console_api/features/__init__.py`
- `api/tests/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
The control-plane framework every feature codes against. Wave 0 runs three API tasks in parallel against the
interfaces FROZEN in this document: **api_core** (this task), **api_trino** (Trino client, query API, sqlsafe, tags,
timeparse, comments) and **api_events** (event ingest, query_events, sqlnorm, watermark, event fixtures).
`main.py` imports sibling modules defensively (missing module = warning, not crash) so the three can merge in any order.

## Stack
Python 3.12-slim, uvicorn **single process** (workers=1; required by the completed_seq writer), 0.0.0.0:8700.
pyproject dependency SUPERSET (features never edit pyproject/locks): fastapi, uvicorn[standard], httpx,
psycopg[binary,pool]>=3.2, pydantic-settings, sqlglot, croniter, cryptography, pyyaml, aiosmtplib, boto3,
python-multipart, tzdata. Dev: pytest, pytest-asyncio (asyncio_mode=auto), ruff.
pytest testpaths: tests, tests_trino, tests_events, console_api/features (feature tests live in features/<id>/tests/).
Dockerfile installs the package, then `pip install -r` every `console_api/features/*/requirements.txt` (glob, may be none).
Do NOT edit deploy/compose.yaml (infra_ops owns it); service `api` already exists there.

## core/settings.py
`Settings` (env prefix CONSOLE_), `get_settings()` cached:
database_url; trino_host='trino'; trino_port=8080; trino_user='console'; public_trino_url='http://localhost:8080';
env='dev'; env_map='console_dev=dev,console_prod=prod' (Trino node.environment -> Trino Console env); admins='admin';
auth_mode='header' (header|session); event_retention_days=30; store_plans=True; store_plans_min_wall_s=0.0;
ingest_drop_sources='console-healthcheck'; internal_sources='console-internal,console-healthcheck';
secret_key (Fernet; documented dev default, log a warning when used); trino_reader_password='trino_reader';
smtp_host='mailpit'; smtp_port=1025; webhook_allowlist='' (host globs; empty = allow all in dev); disabled_features=''.

## core/db.py
`Db` over psycopg_pool.AsyncConnectionPool, dict_row, every connection runs `SET search_path = console, public`.
Methods fetch(sql,*args)->list[dict], fetchrow, fetchval, execute->rowcount, executemany;
`async with db.transaction() as conn` exposes the same methods. Placeholders %s; wrap dict/list with Jsonb.

## Schemas and the Trino-facing boundary
000_core.sql creates schemas `console` (all feature tables) and `console_public` (ONLY views meant for Trino users),
plus `core_schema_migrations`. At startup (before migrations) `ensure_trino_reader()` creates/updates role
`trino_reader` LOGIN PASSWORD settings.trino_reader_password, `GRANT USAGE ON SCHEMA console_public`,
`ALTER DEFAULT PRIVILEGES IN SCHEMA console_public GRANT SELECT ON TABLES TO trino_reader`. Nothing in `console`
is granted. infra_ops re-points the Trino `postgres` catalog at trino_reader, so
`SELECT * FROM postgres.console.catalogs_admin_secrets` fails while `postgres.console_public.console_freshness` works.

## core/migrations.py
Table core_schema_migrations(feature_id, filename, checksum, applied_at, PK(feature_id, filename)).
Core files `core/migrations/NNN_*.sql` run first (000 is yours; 010+ belong to api_events), then each feature's
`migrations_dir/NNN_*.sql` in loader topo order. One transaction per file under
`pg_advisory_xact_lock(hashtext('console_migrations'))`. Checksum mismatch on an applied file marks the feature failed
(for core: abort startup).

## core/feature.py
`@dataclass Feature(id, title, router=None, migrations_dir=None, workers=[], on_startup=None, requires=[], optional=[])`.
id == directory name, ^[a-z][a-z0-9_]*$. workers/on_startup are `async fn(ctx)`. `requires` = hard deps (feature ids),
`optional` = soft ordering hints.

## core/loader.py
1. Discover `console_api.features.*` with pkgutil, import, read FEATURE; skip CONSOLE_DISABLED_FEATURES.
2. Topologically sort by requires+optional (stable, alphabetical tiebreak). `requires` cycles: every member failed; `optional` edges that would close a cycle are dropped.
   A feature whose `requires` entry is missing/failed/disabled is failed with error `missing dependency: <id>`.
3. In order: migrations, `include_router(prefix=/api/v1/<id>)`, on_startup(ctx), start workers as supervised tasks
   (restart with backoff 1s..60s, log traceback). Any exception in import/migration/startup marks that feature failed;
   the app never crashes because of one feature.
4. App is created with `redirect_slashes=False`; `add_root_aliases(app)` registers every route whose path ends at the
   feature prefix for both `/api/v1/x` and `/api/v1/x/` (no 307 behind nginx).
5. on_startup may only `registry.register(...)` and `bus.subscribe`; calling other features' services there is
   forbidden (resolve lazily at call time, handle None).

## core/context.py, core/deps.py
`Ctx(db, trino, settings, bus, registry, log)`; trino comes from api_trino `get_trino()` (lazy import).
deps: `get_ctx(request)`; `current_user(request)`: auth_mode=header -> header X-Console-User or 'anonymous';
auth_mode=session -> `registry.get('authn','session')(request)` returns user or raises 401 (the `auth` feature provides it);
`is_admin(user)` (settings.admins, or authn roles when present); `require_admin` (403);
`effective_run_as(user, requested)` returns requested only for admins, else user.

## core/bus.py
In-process EventBus: `publish(topic, dict)` never blocks; per-subscriber Queue(10000), drop+warn when full;
`subscribe(topic)` async iterator; `on(topic)` decorator. At-most-once; durable consumers use watermarks/tables.
FROZEN topics:
- `query.created`, `query.completed`: query_events row minus plan fields (api_events).
- `run.finished`: {target_type, target_id, target_name, run_id, state: succeeded|failed|cancelled, trigger,
  started_at, finished_at, error, outputs: [fqn]}
- `incident.opened`, `incident.resolved`: incidents row.
- `schedule.fired`: {schedule_id, fire_id, target_type, target_id, run_id}
- `catalog.changed`: {name, action}; `tag.changed`: {fqn, key}; `team.changed`: {team, action}

## core/runs.py
`async def finish(ctx, *, target_type, target_id, target_name, run_id, state, trigger, started_at, finished_at,
error=None, outputs=(), owner=None, team=None)` publishes `run.finished`. EVERY schedule_target implementation and
every run engine (jobs, dags, managed_mv, quality_checks, repl_jobs, repl_cdc) calls it exactly once per run_id it
created. `owner` and `team` are who the run target belongs to (jobs and dags pass the job's or DAG's owner and team);
consumers such as incidents use them to route a failure.

## core/registry.py
`register(kind, name, obj)`, `get(kind, name)` -> obj|None, `all(kind)` -> dict. Kinds: `service` (keyed by feature id),
`schedule_target` (async fn(ctx, target_id, params, trigger) -> run_id; must lead to exactly one run.finished),
`job_action` (async fn(ctx, args, run) -> dict), `bundle_provider`, `authz` (async fn(user, action, resource) -> bool),
`authn` (async fn(request) -> user). Consumers must handle None.

## core/bundles.py
Dataclasses BundleFile(path, content: bytes); PlanItem(item_id, provider, kind, name,
action: create|update|noop|conflict|blocked, summary, warnings, payload, needs_secrets: list[str]);
ApplyResult(status: ok|failed|skipped, message, sql). Protocol BundleProvider: id, order,
export(ctx, selection) -> list[BundleFile] (paths prefixed '<id>/'), plan(ctx, files: dict) -> list[PlanItem],
apply(ctx, item) -> ApplyResult.
Provider rules: reference other objects by NAME, never surrogate ids; skip generated objects (their owner regenerates them);
strip every `[console:...]` comment tail; never export secrets (emit `{"$secret_ref": "<scope>.<key>"}` and list it in
needs_secrets); deterministic (sorted keys, LF, indent 2).
Provider order: catalogs 10, teams 15, workflow_rbac 16, schemas 20, ddl 30, comments 35, jobs 40, managed_mv 45,
dags 50, schedules 55, business_logic 60, quality_checks 65, freshness_sla 66, gov_tags_export 70, notify 80.

## core/core_api.py and main.py
- GET /api/v1/health {status: ok|degraded, db, trino, trino_version, env, auth_mode, features: {ok, failed}}; 503 only when the DB is down.
- GET /api/v1/features [{id, title, status: ok|failed|disabled, error, requires}] (the UI feature-detects with this).
- GET /api/v1/settings/public {env, public_trino_url, trino_version, auth_mode}.
main.py: app, core_api router, then try-import `console_api.core.query_api.router` (api_trino) and
`console_api.core.events.router` + `WORKERS` (api_events); supervise every core WORKERS entry; then loader.
Request body limit for /api/v1/events/trino: 32MB.

## Registry index (FROZEN names; verify.sh checks every registered name appears here)
| kind | name | signature (owner) |
| --- | --- | --- |
| service | freshness | get(fqn)->{last_data_change_at, kind, last_writer, last_query_id, source, last_snapshot_id}|None; list(stale_minutes)->[...]; set_kind(fqn, kind) |
| service | lineage | upstream(fqn, depth)/downstream(fqn, depth)->[{fqn, kind, distance, path}]; graph(root, direction, depth, columns); column_upstream(fqn_col); column_downstream(fqn_col) |
| service | teams | resolve_team(user, groups, client_tags, source, catalog=None)->str; members(team); team_of_user(user) |
| service | gov_tags | effective_contacts(fqn); get_tags(fqn); set_tag(fqn, key, value, source, actor); add_suggestion(...); count_team_refs(team) |
| service | cost_model | cost_for(query_id) |
| service | cluster_overview | latest_sample() |
| service | incidents | open(kind, title, severity, fqn=None, detail={}, dedup_key=None, source_feature=None); resolve(dedup_key=None, id=None, resolution='') |
| service | notify | send(kind, title, body, severity, fqn=None, link=None, recipients=None, dedup_key=None, team=None); resolve(fqn, kind, severity) |
| service | jobs | create_job(spec); update_job(id, spec); enqueue_run(job_id, trigger, params, run_as, extra_tags=()); get_run(id) |
| service | schedules | upsert_for_target(target_type, target_id, cron, **opts); list_for_target(target_type, target_id); pause_for_target(...) |
| service | dags | create_or_replace_generated(name, nodes, edges, generated_by); run(dag_id, trigger, params, only_nodes=None); plan(dag_id, only_nodes) |
| service | managed_mv | get(fqn); staleness(id); refresh(id); managed_fqns() |
| service | quality_checks | create(spec) |
| service | environments | trino_url(name); api_url(name); list() |
| service | catalogs_admin | create; update; apply_version; disable; get_definition; store_secret(ref, value) |
| service | connector_health | error_rate(catalog, since, until); probe(catalog) |
| service | impact_analysis | impact(fqn, depth); match_consumer(user, source, tags) |
| service | sql_lint | check(statements, catalog, schema); io(sql) |
| service | llm | complete(system, messages, max_tokens, json_mode); status() |
| service | nl2sql_context | prompt(question, catalog, schema, budget_tokens) |
| service | pod_registry | list_tables() |
| service | pod_freshness | current(pod_id) |
| service | health_score | get(fqn) |
| service | repl_schema_drift | check(job_id) |
| service | workflow_rbac | check_writes(team, statements) |
| service | bundle_export | verify(zip_bytes, key) |
| service | repl_jobs | get(job_id); run(job_id, trigger="manual", run_as=None)->run_id; pause(job_id, reason); resolve_target(target_type, name) |
| service | gov_ai_fill | generate(fqn, user=None) |
| authz | workflow_rbac | check(user, action, resource) |
| authn | session | resolver(request) (auth) |
| schedule_target | job, dag, mv, check, repl | see owners |
| job_action | managed_mv.refresh | {mv_id} |
| bundle_provider | <provider id> | plan(files)/apply/export per core/bundles.py; ids and order in core/bundles.PROVIDER_ORDER |

## Test kit (your part)
`console_api.testing`: `__init__` re-exports (try-import siblings' FakeTrino and make_trino_event);
`db.py`: FakeDb.when(regex, rows) records `.executed`; `pg_db` fixture (CONSOLE_TEST_DATABASE_URL; throwaway schema
`test_<task>_<rand>` used as search_path; runs core + named feature migrations; skips when unset); `make_ctx(**overrides)`;
`app_client(feature_ids, **fakes)` httpx.AsyncClient over ASGITransport; `assert_run_finished_once(bus, run_id)`.
`pytest_plugin.py`: registers marker `integration`, auto-skips when :8700 is down.

## Acceptance
- [ ] `docker compose -f deploy/compose.yaml build api` succeeds; /api/v1/health -> ok (trino_version 484 once api_trino merged).
- [ ] Two dummy features apply migrations exactly once across restarts; editing an applied file fails only that feature.
- [ ] A feature raising on import is failed, others load; a feature with `requires=['missing']` is failed 'missing dependency'.
- [ ] Topo order: B(requires A) migrates and starts after A even though B sorts first alphabetically.
- [ ] GET /api/v1/x and /api/v1/x/ both 200 for a dummy root route (no 307).
- [ ] trino_reader can read a console_public view and is denied on a console table (pg test).
- [ ] A crashing worker restarts with backoff. Bus drops (not blocks) when a queue is full.
- [ ] ruff clean; pytest -m 'not integration' passes.

## Tests
Loader isolation/topo/cycles, migration runner (pg_db), bus, registry, deps (header vs session), runs.finish, root aliases.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
