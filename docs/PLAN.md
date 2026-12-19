# Trino Console plan

Trino Console is an open, Starburst-style web console and control plane on public **Trino 484** that closes the gaps in [wishlist.md](wishlist.md). This plan is executed by a swarm of Claude agents, one task per agent, wave by wave. Each task's full spec is in `docs/features/<id>.md`.

**126 tasks in 6 waves** -- models: opus 2, sonnet 75, haiku 49.

## Ranking rationale

Ranked by impact/effort, gated by dependency depth and by who must freeze a contract first. Wave 0 freezes every shared contract in parallel: the API core is split three ways (framework on opus; Trino layer and event ingest on sonnet) and the UI into shell + component library, so no single serial task blocks the swarm; seed data, infra, a Trino fact scout and the smoke script run alongside. The critic's blockers are fixed in those contracts: a single-writer completed_seq under an advisory lock plus a shared watermark helper, a frozen lowercase fqn helper with $suffix stripping, an `internal` flag, a console/console_public Postgres split behind a trino_reader role, a dependency superset in pyproject/package.json, run.finished as a hard contract with outputs, parsed output_table for failed writes (verified live), a literal-secrets policy with a bundle secrets step, and one COMMENT tail format. Wave 1 pulls the top-5 engines forward (jobs, schedules, incidents, freshness, cost, workload types, lineage, usage, teams, tags) next to the Starburst-style console (editor, explorer, cluster, history, query detail) and the two risk-retiring spikes (sidecar on OSS Trino, ai-functions/Databricks/OpenLineage). Wave 2 lands DAGs, managed MVs, checks, SLAs, notify, chargeback, anomalies, catalogs, impact and sensitive reads at their earliest feasible depth. Wave 3 completes the top-5 asks (subscriptions, workbench, MV groups, promotion export, replication, rollout, health). Waves 4-5 add depth, UIs over finished APIs, sidecar policy/parity/audit, optional services and CDC. Large full-stack tasks are split into *_api (sonnet) and *_ui (haiku) halves coded against a written contract. Models: opus only for api_core (the framework everyone depends on) and repl_cdc (exactly-once offsets); sonnet for state machines, parsers, hub contracts (gov_tags, usage, freshness) and the larger UIs; haiku for CRUD, read-only aggregations, scripts and pages over defined endpoints.

## How the swarm runs

1. **Waves are dependency layers.** A task starts only when every `depends_on` task is merged. Within a wave, tasks run in parallel (cap ~12 agents at once, and at most 4 running integration tests against the shared stack).
2. **One agent per task, one git worktree per agent** (`git worktree add ../wt-<id> -b task/<id>`), own `node_modules`, own uvicorn on port 8700+N against the shared Postgres/Trino, test DB schema `test_<id>_*`, Trino scratch schema `iceberg.scratch_<id>` (dropped after). Agents never rebuild or restart shared containers.
3. **Model tiers.** opus: api_core, repl_cdc. sonnet: contracts, engines, state machines, parsers, larger UIs. haiku: CRUD, read-only aggregations, scripts, pages over defined endpoints. A haiku task that fails its gate twice is re-run on sonnet.
4. **Split tasks.** `<x>_api` and `<x>_ui` halves run in the same wave against the contract written in the API spec; the gate verifies them together.
5. **Verification gate per wave (integrator/orchestrator).** Merge branches in dependency order; `scripts/tc.sh up` (rebuild, Trino restart when conf.d/listeners changed); `scripts/tc.sh seed` (+ `--demo` from wave 3); `scripts/verify.sh --integration` (contract lint, ruff, pytest, UI typecheck/lint/test/build/size, Trino, `scripts/smoke.py`); fix or bounce failures to the owning task; push the sidecar subtree once (`scripts/tc.sh sidecar-sync push`); set status to `done` in the tables below. A wave is closed only when verify is green.
6. **Reports.** Each agent reports: what was built, acceptance evidence, contract deviations, requested shared-file changes, sidecar files touched.

## Common rules for every task

1. **Ownership.** Edit only your `owns_paths` (and append findings to your own spec). Never edit `api/pyproject.toml`, `ui/package.json` or lock files: both declare a dependency superset (aiosmtplib, boto3, python-multipart, tzdata, sqlglot, croniter, cryptography, pyyaml; sql-formatter, reactflow, dagre, js-yaml, monaco). Extra Python deps go in `api/console_api/features/<id>/requirements.txt`; extra npm deps are requested in the report.
2. **Postgres.** Tables live in schema `console` (search_path), prefixed with the feature id; other features read only documented views or services. Views for Trino users go in `console_public` (granted to `trino_reader`); nothing else is visible through the Trino `postgres` catalog.
3. **FQNs** are produced only by `core.sqlsafe.fqn()` (lowercase, unquoted, dot-joined; `$suffix` stripped by ingest).
4. **query_events consumers** use `core.watermark.batch(ctx, '<feature>')`, which excludes `internal` rows (Trino Console crawls/probes) by default, and stay idempotent.
5. **Trino** only via `core.trino`; source `console-<feature>` for user/job work, `console-internal` for crawls; tags via `console_tags()`.
6. **Runs.** Every run engine / schedule_target calls `core.runs.finish()` exactly once per run (with `outputs` = fqns written).
7. **Registry.** Register in `on_startup` only; resolve other services lazily and handle `None`; declare `requires`/`optional` in `Feature`; every registered name is listed in api_core.md's Registry index.
8. **Security.** Admin/destructive endpoints use `require_admin`; `run_as` = `effective_run_as()`; secrets never in responses, logs or bundles.
9. **HTTP.** Routes under `/api/v1/<feature>`; root routes answer with and without trailing slash; list endpoints return `{items, total}`.
10. **UI.** `index.tsx` is light (pages via `lazy`); no cross-feature imports; detect features with `useFeatureInstalled(id)`; paths must pass the shell collision test (explorer owns `catalogs/*`, tools use `data/...`); sub-pages set `parent`; theme variables only.
11. **Tests.** Unit tests with FakeTrino/FakeDb/pg_db; integration tests marked `integration`; use the GOLDEN contract files of hub features (teams, gov_tags, usage) when you consume them.
12. **Docker.** Optional services in `deploy/services/<id>.yaml` under a profile, paths relative to `deploy/`; Trino config only via the conf.d/listeners mounts (infra_ops convention); no more than two optional profiles at once on a laptop.
13. **Sidecar** (`sidecar/` is a git subtree of the starkey repo): never push; the orchestrator syncs once per wave.

## Verified Trino 484 facts used by this plan

Verified live on the running container (details and the remaining checks: `docs/trino-verified.md`, task trino_verify):

- CREATE OR REPLACE VIEW, ALTER TABLE RENAME and ALTER COLUMN SET DATA TYPE (int -> bigint) work on the Iceberg REST catalog; information_schema.views has view_definition.
- EXPLAIN (TYPE VALIDATE) accepts DDL (DROP, CTAS); EXPLAIN (TYPE IO, FORMAT JSON) gives inputs + outputTable for CTAS/INSERT (not DELETE).
- A failed-analysis INSERT event has no ioMetadata.output (ingest parses the target); runtime failures keep it. `t$snapshots` reads appear as table `t$snapshots`.
- Every event carries context.environment (node.environment) -> env mapping; `http-event-listener.connect-http-headers` exists.
- The compose healthcheck currently emits a trino-cli `SELECT 1` every 5s (moved to source console-healthcheck and dropped).
- /v1/status has heapUsed/heapAvailable; /v1/node is 404; JMX querymanager exposes `failedqueries.oneminute.count` etc.; heap JMX is a composite string.
- checksum() returns varbinary; bitwise_xor_agg and bitwise_and(from_big_endian_64(xxhash64(..)), 255) work (reconcile).
- Plugins present: ai-functions, delta-lake, lakehouse, duckdb, kafka, openlineage, opa, ranger, resource-group-managers, ldap-group-provider.
- Native MVs on Iceberg REST, ALTER CATALOG SET PROPERTIES, CREATE OR REPLACE CATALOG, SHOW CREATE CATALOG and CREATE BRANCH are unsupported; ${ENV:X} fails when unset.

## Low-hanging fruit (ranked)

| Rank | Task | Wave | Model | Effort | Impact | Why it is cheap |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | [catalog_explorer](features/catalog_explorer.md) | 1 | sonnet | M | 5 | UI over a frozen API |
| 2 | [catalog_explorer_api](features/catalog_explorer_api.md) | 1 | sonnet | M | 5 | small, contract-driven |
| 3 | [cost_model](features/cost_model.md) | 1 | sonnet | M | 5 | reads query_events only |
| 4 | [freshness](features/freshness.md) | 1 | sonnet | M | 5 | reads query_events only |
| 5 | [traffic_generator](features/traffic_generator.md) | 1 | sonnet | M | 5 | reads query_events only |
| 6 | [workload_classifier](features/workload_classifier.md) | 1 | haiku | M | 5 | reads query_events only |
| 7 | [freshness_sla](features/freshness_sla.md) | 2 | sonnet | M | 5 | small, contract-driven |
| 8 | [gov_sensitive_reads](features/gov_sensitive_reads.md) | 2 | sonnet | M | 5 | small, contract-driven |
| 9 | [impact_analysis](features/impact_analysis.md) | 2 | sonnet | M | 5 | small, contract-driven |
| 10 | [trino_verify](features/trino_verify.md) | 0 | haiku | S | 4 | UI over a frozen API |
| 11 | [query_editor](features/query_editor.md) | 1 | sonnet | L | 5 | UI over a frozen API |
| 12 | [query_editor_api](features/query_editor_api.md) | 1 | haiku | S | 4 | reads query_events only |
| 13 | [teams](features/teams.md) | 1 | haiku | S | 4 | small, contract-driven |
| 14 | [chargeback_ui](features/chargeback_ui.md) | 2 | haiku | S | 4 | UI over a frozen API |
| 15 | [gov_inventory](features/gov_inventory.md) | 2 | haiku | S | 4 | small, contract-driven |
| 16 | [gov_owner_inference](features/gov_owner_inference.md) | 2 | haiku | S | 4 | reads query_events only |
| 17 | [pod_registry](features/pod_registry.md) | 2 | haiku | S | 4 | small, contract-driven |
| 18 | [profile_to_check](features/profile_to_check.md) | 3 | haiku | S | 4 | small, contract-driven |
| 19 | [seed_demo_config](features/seed_demo_config.md) | 3 | haiku | S | 4 | UI over a frozen API |
| 20 | [nl2sql_ui](features/nl2sql_ui.md) | 4 | haiku | S | 4 | UI over a frozen API |
| 21 | [infra_ops](features/infra_ops.md) | 0 | sonnet | M | 4 | UI over a frozen API |
| 22 | [seed_data](features/seed_data.md) | 0 | haiku | M | 4 | UI over a frozen API |
| 23 | [cluster_overview](features/cluster_overview.md) | 1 | haiku | M | 4 | small, contract-driven |
| 24 | [iceberg_metadata](features/iceberg_metadata.md) | 1 | haiku | M | 4 | small, contract-driven |
| 25 | [jobs_ui](features/jobs_ui.md) | 1 | haiku | M | 4 | UI over a frozen API |
| 26 | [obs_dashboard](features/obs_dashboard.md) | 1 | haiku | M | 4 | reads query_events only |
| 27 | [query_detail](features/query_detail.md) | 1 | sonnet | M | 4 | reads query_events only |
| 28 | [query_history](features/query_history.md) | 1 | haiku | M | 4 | reads query_events only |
| 29 | [usage](features/usage.md) | 1 | sonnet | M | 4 | reads query_events only |
| 30 | [autocomplete](features/autocomplete.md) | 2 | sonnet | M | 4 | small, contract-driven |
| 31 | [catalogs_admin_ui](features/catalogs_admin_ui.md) | 2 | haiku | M | 4 | UI over a frozen API |
| 32 | [managed_mv_ui](features/managed_mv_ui.md) | 2 | haiku | M | 4 | UI over a frozen API |
| 33 | [nl2sql_context](features/nl2sql_context.md) | 2 | sonnet | M | 4 | small, contract-driven |
| 34 | [notify_ui](features/notify_ui.md) | 2 | haiku | M | 4 | UI over a frozen API |
| 35 | [quality_checks](features/quality_checks.md) | 2 | sonnet | M | 4 | small, contract-driven |
| 36 | [refresh_history](features/refresh_history.md) | 2 | sonnet | M | 4 | small, contract-driven |
| 37 | [storage_growth](features/storage_growth.md) | 2 | haiku | M | 4 | small, contract-driven |
| 38 | [user_profile](features/user_profile.md) | 2 | sonnet | M | 4 | reads query_events only |
| 39 | [import_sql](features/import_sql.md) | 3 | sonnet | M | 4 | small, contract-driven |
| 40 | [pod_freshness](features/pod_freshness.md) | 3 | sonnet | M | 4 | small, contract-driven |
| 41 | [workflow_dashboard](features/workflow_dashboard.md) | 3 | haiku | M | 4 | small, contract-driven |
| 42 | [bundle_import_ui](features/bundle_import_ui.md) | 4 | haiku | M | 4 | UI over a frozen API |
| 43 | [catalog_rollout_ui](features/catalog_rollout_ui.md) | 4 | haiku | M | 4 | UI over a frozen API |
| 44 | [repl_ui](features/repl_ui.md) | 4 | sonnet | M | 4 | UI over a frozen API |
| 45 | [e2e_smoke](features/e2e_smoke.md) | 0 | haiku | S | 3 | UI over a frozen API |
| 46 | [ci_github_actions](features/ci_github_actions.md) | 1 | haiku | S | 3 | UI over a frozen API |
| 47 | [code_snippets](features/code_snippets.md) | 2 | haiku | S | 3 | UI over a frozen API |
| 48 | [environments](features/environments.md) | 2 | haiku | S | 3 | small, contract-driven |
| 49 | [gov_metadata_import](features/gov_metadata_import.md) | 2 | haiku | S | 3 | small, contract-driven |
| 50 | [iceberg_maintenance](features/iceberg_maintenance.md) | 2 | haiku | S | 3 | small, contract-driven |
| 51 | [sql_lint](features/sql_lint.md) | 2 | haiku | S | 3 | small, contract-driven |
| 52 | [workflow_templates](features/workflow_templates.md) | 2 | haiku | S | 3 | small, contract-driven |
| 53 | [cost_alerts](features/cost_alerts.md) | 3 | haiku | S | 3 | small, contract-driven |
| 54 | [dag_edge_inference](features/dag_edge_inference.md) | 3 | haiku | S | 3 | small, contract-driven |
| 55 | [gov_coverage](features/gov_coverage.md) | 3 | haiku | S | 3 | small, contract-driven |
| 56 | [pod_reporter](features/pod_reporter.md) | 3 | haiku | S | 3 | UI over a frozen API |
| 57 | [pod_fleet_ui](features/pod_fleet_ui.md) | 4 | haiku | S | 3 | UI over a frozen API |
| 58 | [tuning_advisor_ui](features/tuning_advisor_ui.md) | 4 | haiku | S | 3 | UI over a frozen API |
| 59 | [workflow_history_ui](features/workflow_history_ui.md) | 4 | haiku | S | 3 | UI over a frozen API |
| 60 | [calendar](features/calendar.md) | 2 | sonnet | M | 3 | small, contract-driven |
| 61 | [connector_health](features/connector_health.md) | 2 | haiku | M | 3 | reads query_events only |
| 62 | [pod_config_builder](features/pod_config_builder.md) | 2 | haiku | M | 3 | small, contract-driven |
| 63 | [source_dbs](features/source_dbs.md) | 2 | haiku | M | 3 | UI over a frozen API |
| 64 | [bundle_tools](features/bundle_tools.md) | 5 | haiku | M | 3 | small, contract-driven |
| 65 | [settings](features/settings.md) | 2 | haiku | S | 2 | small, contract-driven |

## Wave 0: Foundation

Freeze every shared contract in parallel (API framework, Trino layer, event ingest, UI shell, components), seed data, infra, Trino facts and the smoke gate.

| Task | Title | Model | Effort | Impact | Depends on | Status |
| --- | --- | --- | --- | --- | --- | --- |
| [api_core](features/api_core.md) | API framework: app, DB, migrations, topo loader, bus, registry, bundles, runs, auth deps, test DB kit | opus | L | 5 | - | done |
| [api_trino](features/api_trino.md) | API Trino layer: Trino client, query API, sqlsafe/fqn, tags, timeparse, comment tails, FakeTrino | sonnet | M | 5 | - | done |
| [api_events](features/api_events.md) | Event ingest: query_events (+plans), single-writer completed_seq, env/internal mapping, sqlnorm, watermark helper, fixtures | sonnet | L | 5 | - | done |
| [ui_shell](features/ui_shell.md) | UI shell: Vite app, feature registry with lazy pages, nav groups, extension slots, API/Trino clients, nginx | sonnet | M | 5 | - | done |
| [ui_components](features/ui_components.md) | UI component library: DataTable, charts, Monaco wrappers, DagView, CronInput, dialogs, formatters | sonnet | M | 4 | - | done |
| [seed_data](features/seed_data.md) | Seed warehouse and a managed-MV-ready view/mart dependency graph | haiku | M | 4 | - | done |
| [infra_ops](features/infra_ops.md) | Compose hardening, Trino conf.d entrypoint, postgres reader catalog, tc.sh, verify.sh, alert sinks, sidecar sync | sonnet | M | 4 | - | done |
| [trino_verify](features/trino_verify.md) | Scout: verify remaining Trino 484 behaviours and publish docs/trino-verified.md | haiku | S | 4 | - | done |
| [e2e_smoke](features/e2e_smoke.md) | End-to-end smoke script used by every wave gate | haiku | S | 3 | - | done |

## Wave 1: Console and top-5 engines

Starburst-style console (editor, explorer, cluster, history, query detail) plus the engines the top asks need first: jobs, schedules, incidents, freshness, cost, workload types, lineage, usage, teams, tags; sidecar and connector spikes.

| Task | Title | Model | Effort | Impact | Depends on | Status |
| --- | --- | --- | --- | --- | --- | --- |
| [query_editor_api](features/query_editor_api.md) | Query editor API: saved/shared queries and personal history | haiku | S | 4 | api_core, api_trino, api_events | done |
| [query_editor](features/query_editor.md) | Query editor UI: Monaco tabs, run/cancel/explain, results grid, history, saved queries | sonnet | L | 5 | ui_shell, ui_components, api_core, api_trino | done |
| [catalog_explorer_api](features/catalog_explorer_api.md) | Catalog explorer API: tree, table detail, comments, maintenance and guarded DDL actions | sonnet | M | 5 | api_core, api_trino | done |
| [catalog_explorer](features/catalog_explorer.md) | Catalog explorer UI: tree, table page, extension tabs, DDL actions | sonnet | M | 5 | ui_shell, ui_components, api_core, api_trino | done |
| [iceberg_metadata](features/iceberg_metadata.md) | Iceberg metadata browser (snapshots, files, partitions, history, manifests, refs, properties) with summary | haiku | M | 4 | ui_shell, ui_components, api_core, api_trino | done |
| [cluster_overview](features/cluster_overview.md) | Cluster overview: version, nodes, live queries with kill, sampled history | haiku | M | 4 | ui_shell, ui_components, api_core, api_trino | done |
| [query_history](features/query_history.md) | Query history list, failure explorer and summary API | haiku | M | 4 | ui_shell, ui_components, api_core, api_trino, api_events | done |
| [query_detail](features/query_detail.md) | Query detail page: timing, plan, stages and operators, tables, lineage, failure, similar runs | sonnet | M | 4 | ui_shell, ui_components, api_core, api_trino, api_events | done |
| [jobs_api](features/jobs_api.md) | SQL job registry (versioned) and run engine with retries, session carry-over, cancel and actions | sonnet | L | 5 | api_core, api_trino, api_events | done |
| [jobs_ui](features/jobs_ui.md) | Jobs UI: list, statement editor, versions and rollback, runs with statement timeline | haiku | M | 4 | ui_shell, ui_components, api_core, api_trino | done |
| [schedules](features/schedules.md) | Generic cron scheduler for jobs, DAGs, MVs, checks and replication | sonnet | M | 5 | ui_shell, ui_components, api_core, api_trino, api_events | done |
| [incidents](features/incidents.md) | Central incident store: failed writes, failed runs, cluster down; auto-resolve | sonnet | M | 5 | ui_shell, ui_components, api_core, api_trino, api_events | done |
| [freshness](features/freshness.md) | Last-refreshed tracker for every table/view/MV with SQL surface and badges | sonnet | M | 5 | ui_shell, ui_components, api_core, api_trino, api_events | done |
| [workload_classifier](features/workload_classifier.md) | Workload type breakdown: ad hoc / dashboard / workflow / prod app rules engine | haiku | M | 5 | ui_shell, ui_components, api_core, api_trino, api_events | done |
| [cost_model](features/cost_model.md) | Query cost model with pricing config, compute dimensions and top spenders | sonnet | M | 5 | ui_shell, ui_components, api_core, api_trino, api_events | done |
| [teams](features/teams.md) | Teams, members and user/tag-to-team mapping registry (golden contract tests) | haiku | S | 4 | ui_shell, ui_components, api_core, api_trino | done |
| [gov_tags](features/gov_tags.md) | Governance tag and contact store with inheritance, history and suggestion queue | sonnet | M | 5 | ui_shell, ui_components, api_core, api_trino | done |
| [lineage](features/lineage.md) | Lineage graph store: table/column edges from events and view definitions | sonnet | L | 5 | api_core, api_trino, api_events | done |
| [usage](features/usage.md) | Table/column usage analytics, popularity, trending, unused tables and data products | sonnet | M | 4 | ui_shell, ui_components, api_core, api_trino, api_events | done |
| [traffic_generator](features/traffic_generator.md) | Synthetic users/teams/clients traffic, scenario switches and 30-day event backfill | sonnet | M | 5 | seed_data, api_core, api_trino, api_events | done |
| [obs_dashboard](features/obs_dashboard.md) | Built-in observability overview dashboard | haiku | M | 4 | ui_shell, ui_components, api_core, api_trino, api_events | done |
| [ci_github_actions](features/ci_github_actions.md) | CI workflow (lint, unit tests, UI build, gated stack smoke) | haiku | S | 3 | infra_ops, e2e_smoke | done |
| [pod_trino_spike](features/pod_trino_spike.md) | Spike: run the Starkey sidecar against public Trino 484 (router paths, auth headers, paging) | sonnet | M | 4 | api_core, api_trino, api_events | done |
| [connector_spikes](features/connector_spikes.md) | Spikes: ai-functions plugin, Delta/Unity (Databricks) access, OpenLineage keys | sonnet | M | 3 | trino_verify | done |

## Wave 2: Orchestration, alerting and insight depth

DAGs, managed MVs, checks, SLAs, notify, chargeback, anomalies, catalog management, impact analysis, sensitive reads, governance inventory, auth, settings, LLM gateway, pods registry and optional services.

| Task | Title | Model | Effort | Impact | Depends on | Status |
| --- | --- | --- | --- | --- | --- | --- |
| [dags](features/dags.md) | SQL DAGs: definition, validation, dependency-ordered execution with hold-and-explain | sonnet | L | 5 | jobs_api, schedules | done |
| [managed_mv_api](features/managed_mv_api.md) | Managed materialized views on Iceberg REST (versioned CTAS + view swap + freshness) | sonnet | L | 5 | jobs_api, schedules, freshness, lineage | done |
| [managed_mv_ui](features/managed_mv_ui.md) | Managed MV UI: list, detail, refresh history, schedule, Save-as-MV editor action | haiku | M | 4 | ui_shell, ui_components, api_core, api_trino | done |
| [quality_checks](features/quality_checks.md) | SQL data quality checks with templates, schedules, write triggers and history | sonnet | M | 4 | schedules, incidents | done |
| [freshness_sla](features/freshness_sla.md) | Freshness SLAs (daily-by / max-age) with breach incidents | sonnet | M | 5 | freshness, incidents | done |
| [notify_api](features/notify_api.md) | Notification engine: channels, routing to owners/teams, dedupe/throttle, outbox, inbox | sonnet | L | 5 | gov_tags, teams, infra_ops, api_core, api_trino, api_events | done |
| [notify_ui](features/notify_ui.md) | Alerts UI: inbox, outbox, channels and routing admin, topbar bell | haiku | M | 4 | ui_shell, ui_components, api_core, api_trino | done |
| [chargeback_api](features/chargeback_api.md) | Team chargeback/showback reports with budgets, idle allocation and snapshots | sonnet | M | 5 | cost_model, teams, workload_classifier | done |
| [chargeback_ui](features/chargeback_ui.md) | Chargeback UI: month report, budgets, drill-down, CSV and snapshots | haiku | S | 4 | ui_shell, ui_components, api_core, api_trino | done |
| [anomalies](features/anomalies.md) | Runtime anomaly detection with likely cause (growth, plan change, queueing, connector latency) | sonnet | L | 4 | ui_shell, ui_components, api_core, api_trino, api_events | done |
| [catalogs_admin_api](features/catalogs_admin_api.md) | Dynamic catalog management: versioned definitions, secrets, drop+create with rollback, reconcile | sonnet | L | 5 | api_core, api_trino, api_events | done |
| [catalogs_admin_ui](features/catalogs_admin_ui.md) | Catalog admin UI: list with drift, connector wizard, edit, versions, rollback | haiku | M | 4 | ui_shell, ui_components, api_core, api_trino | done |
| [environments](features/environments.md) | Environment registry (dev/uat/prod) with remote ping and env switcher | haiku | S | 3 | ui_shell, ui_components, api_core, api_trino | done |
| [code_snippets](features/code_snippets.md) | Query to code snippets (Python, SQLAlchemy/pandas, JDBC, dbt, curl, sidecar) | haiku | S | 3 | ui_shell, ui_components | done |
| [autocomplete](features/autocomplete.md) | Popularity-ranked context-aware SQL autocomplete endpoint | sonnet | M | 4 | usage, api_core, api_trino | done |
| [lineage_ui](features/lineage_ui.md) | Visual dependency map with freshness, failures, owners and broken-flow mode | sonnet | L | 5 | lineage, freshness, gov_tags, ui_shell, ui_components | done |
| [gov_inventory](features/gov_inventory.md) | Catalog object inventory sync for governance | haiku | S | 4 | gov_tags, api_core, api_trino | done |
| [gov_owner_inference](features/gov_owner_inference.md) | Rule-based owner/producer inference from write events | haiku | S | 4 | gov_tags, teams, api_core, api_trino, api_events | done |
| [gov_metadata_import](features/gov_metadata_import.md) | Bulk import/export of tags and contacts (YAML/CSV, data-product YAML) + bundle provider | haiku | S | 3 | gov_tags, ui_shell, ui_components | done |
| [gov_tag_propagation](features/gov_tag_propagation.md) | Sensitivity tag propagation through column lineage | sonnet | M | 4 | lineage, gov_tags | done |
| [settings](features/settings.md) | User preferences, Trino session properties browser and About page | haiku | S | 2 | ui_shell, ui_components, api_core, api_trino | done |
| [llm_gateway](features/llm_gateway.md) | LLM gateway (Anthropic, Ollama, stub) with optional Ollama service | sonnet | M | 4 | api_core, api_trino | done |
| [pod_registry](features/pod_registry.md) | Embedded data pod registry and heartbeats | haiku | S | 4 | ui_shell, ui_components, api_core, api_trino | done |
| [source_dbs](features/source_dbs.md) | Source databases (Postgres, MySQL) with changing OLTP data for replication/federation demos | haiku | M | 3 | infra_ops | done |
| [sql_lint](features/sql_lint.md) | SQL validation and dry-run (EXPLAIN VALIDATE/IO, risky statement warnings) | haiku | S | 3 | ui_shell, ui_components, api_core, api_trino | done |
| [impact_analysis](features/impact_analysis.md) | Impact analysis API with consumer (dashboard/app) registry | sonnet | M | 5 | lineage, usage, gov_tags | done |
| [gov_sensitive_reads](features/gov_sensitive_reads.md) | Sensitive column read tracking and access report | sonnet | M | 5 | gov_tags, lineage, ui_shell, ui_components | done |
| [nl2sql_context](features/nl2sql_context.md) | NL-to-SQL schema context builder | sonnet | M | 4 | usage, api_core, api_trino | done |
| [connector_health](features/connector_health.md) | Per-catalog probes and error-rate monitor | haiku | M | 3 | ui_shell, ui_components, api_core, api_trino, api_events | done |
| [storage_growth](features/storage_growth.md) | Storage growth trends per catalog/schema/table from Iceberg metadata | haiku | M | 4 | ui_shell, ui_components, api_core, api_trino | done |
| [user_profile](features/user_profile.md) | Per-user workload profile and personal recurring-query profile (My queries) | sonnet | M | 4 | ui_shell, ui_components, api_core, api_trino, api_events | done |
| [auth](features/auth.md) | Local authentication: users, login, session cookie, roles (opt-in auth_mode=session) | sonnet | M | 4 | ui_shell, ui_components, api_core, api_trino | done |
| [refresh_history](features/refresh_history.md) | Refresh and scheduled-run history (observability for cron-scheduled MVs and jobs) | sonnet | M | 4 | jobs_api, ui_shell, ui_components | done |
| [iceberg_maintenance](features/iceberg_maintenance.md) | Built-in Iceberg maintenance policies (optimize, expire, orphans) as scheduled jobs | haiku | S | 3 | jobs_api, schedules, ui_shell, ui_components | done |
| [workflow_templates](features/workflow_templates.md) | Workflow templates gallery for self-service | haiku | S | 3 | jobs_api, ui_shell, ui_components | done |
| [calendar](features/calendar.md) | Calendar view for schedules with overlaps and detected schedules | sonnet | M | 3 | schedules, ui_shell, ui_components | done |
| [workload_impact](features/workload_impact.md) | Dashboard and prod-app impact incidents and status board | sonnet | M | 4 | workload_classifier, incidents | done |
| [pod_config_builder](features/pod_config_builder.md) | Pod tenant config builder wizard (YAML, compose, Helm values) | haiku | M | 3 | catalog_explorer_api, ui_shell, ui_components | done |
| [explorer_search](features/explorer_search.md) | Global search across tables, columns, saved queries ranked by popularity | haiku | M | 3 | usage, catalog_explorer_api, query_editor_api, ui_shell, ui_components | done |
| [metrics_export](features/metrics_export.md) | Prometheus metrics exporter and optional Grafana stack | haiku | M | 2 | cluster_overview, infra_ops | done |
| [resource_groups](features/resource_groups.md) | Resource groups manager (DB-backed) with UI, as the tuning target for queueing | sonnet | M | 3 | cluster_overview, infra_ops, ui_shell, ui_components | done |
| [marquez_lineage](features/marquez_lineage.md) | Optional Marquez with Trino OpenLineage listener | sonnet | M | 2 | lineage, infra_ops, connector_spikes | done |

## Wave 3: Complete the top-5 asks

Upstream-failure subscriptions, visual workbench, coordinated MV refresh, importers, promotion export, prod env, replication, canary rollout, health score, governance console, NL-to-SQL API, pod reporter/freshness, demo config.

| Task | Title | Model | Effort | Impact | Depends on | Status |
| --- | --- | --- | --- | --- | --- | --- |
| [subscriptions](features/subscriptions.md) | Subscribe to upstream failures following lineage | sonnet | M | 5 | lineage, notify_api, incidents, ui_shell, ui_components | done |
| [cost_alerts](features/cost_alerts.md) | Cost spike, budget and runaway-query alerts | haiku | S | 3 | cost_model, chargeback_api, incidents, ui_shell, ui_components | done |
| [bundle_export](features/bundle_export.md) | Promotion bundle export (catalogs, schemas, DDL, comments, providers) with signing | sonnet | L | 5 | catalogs_admin_api, environments, ui_shell, ui_components | done |
| [prod_env](features/prod_env.md) | Second Trino environment (prod, reusable for UAT) for promotion demos | sonnet | L | 4 | environments, infra_ops | done |
| [repl_jobs](features/repl_jobs.md) | Managed incremental replication jobs into Iceberg (full + watermark MERGE) | sonnet | L | 5 | catalogs_admin_api, schedules, source_dbs, incidents | done |
| [gov_metadata_ui](features/gov_metadata_ui.md) | Governance metadata console: browse objects, edit tags/contacts, review suggestions | haiku | M | 4 | gov_tags, gov_inventory, gov_owner_inference, ui_shell, ui_components | done |
| [gov_ai_fill](features/gov_ai_fill.md) | AI fill of metadata gaps (descriptions, domain, sensitivity) with heuristics fallback | sonnet | M | 4 | llm_gateway, gov_inventory, gov_tags | done |
| [gov_coverage](features/gov_coverage.md) | Metadata coverage scorecard | haiku | S | 3 | gov_inventory, gov_tags, ui_shell, ui_components | done |
| [gov_comment_sync](features/gov_comment_sync.md) | Mirror governance tags into Trino COMMENTs and import existing ones | sonnet | M | 3 | gov_tags, gov_inventory | done |
| [workflow_dashboard](features/workflow_dashboard.md) | Orchestration overview dashboard (runs, failures, held DAGs, cost per workflow) | haiku | M | 4 | jobs_api, dags, ui_shell, ui_components | done |
| [dag_edge_inference](features/dag_edge_inference.md) | Suggest DAG edges from observed lineage | haiku | S | 3 | dags, jobs_api, lineage | done |
| [storage_bucket_usage](features/storage_bucket_usage.md) | Object-store bucket usage trends and orphan-file estimates | sonnet | M | 3 | storage_growth, ui_shell, ui_components | done |
| [tuning_advisor](features/tuning_advisor.md) | Config tuning advisor: rule framework, rules R1-R4, findings API | sonnet | M | 4 | catalogs_admin_api, api_core, api_trino, api_events | done |
| [business_logic](features/business_logic.md) | Portable business logic registry (managed views, routines, snippets) as bundle assets | sonnet | M | 3 | sql_lint, query_editor, ui_shell, ui_components | done |
| [import_sql](features/import_sql.md) | Import SQL files/folders as jobs and an inferred DAG | sonnet | M | 4 | jobs_api, dags, sql_lint, ui_shell, ui_components | done |
| [import_dbt](features/import_dbt.md) | Import dbt projects from compiled manifest.json | sonnet | M | 4 | jobs_api, dags, managed_mv_api, ui_shell, ui_components | done |
| [import_airflow](features/import_airflow.md) | Import Airflow SQL DAGs by static AST analysis | sonnet | M | 3 | jobs_api, dags, schedules, ui_shell, ui_components | done |
| [workflow_ui](features/workflow_ui.md) | Visual workflow workbench: DAG canvas editor and live run view | sonnet | L | 5 | dags, ui_shell, ui_components | done |
| [mv_groups](features/mv_groups.md) | Coordinated MV refresh: auto-derived MV chains with hold-until-fresh | sonnet | M | 5 | managed_mv_api, dags, ui_shell, ui_components | done |
| [workflow_state_iceberg](features/workflow_state_iceberg.md) | Workflow definitions and run history mirrored into Iceberg (portable, time-travel) | sonnet | L | 4 | jobs_api, dags, managed_mv_api | done |
| [workflow_rbac](features/workflow_rbac.md) | Self-service team ownership and permissions for workflows | sonnet | M | 3 | jobs_api, dags, teams, ui_shell, ui_components | done |
| [event_triggers](features/event_triggers.md) | Data-driven triggers on upstream Iceberg table change | sonnet | M | 3 | jobs_api, dags, managed_mv_api, ui_shell, ui_components | done |
| [health_score](features/health_score.md) | Health score per table and data product | sonnet | M | 4 | freshness_sla, quality_checks, usage, incidents, ui_shell, ui_components | done |
| [profile_to_check](features/profile_to_check.md) | One-click scheduled check from personal query profile | haiku | S | 4 | user_profile, quality_checks, schedules, ui_shell, ui_components | done |
| [catalog_rollout_api](features/catalog_rollout_api.md) | Live connector config rollout via canary catalog with automatic rollback | sonnet | L | 5 | catalogs_admin_api, connector_health, incidents | done |
| [gov_audience_flagging](features/gov_audience_flagging.md) | Flag sensitive data feeding broader-audience dashboards/apps | sonnet | M | 4 | gov_sensitive_reads, impact_analysis, incidents, teams, ui_shell, ui_components | done |
| [nl2sql_assistant](features/nl2sql_assistant.md) | NL-to-SQL assistant API with safety guard and validate-repair loop | sonnet | M | 4 | nl2sql_context, llm_gateway | done |
| [pod_reporter](features/pod_reporter.md) | Sidecar-side Trino Console registration and heartbeat reporter | haiku | S | 3 | pod_registry, pod_trino_spike | done |
| [pod_freshness](features/pod_freshness.md) | Pod snapshot lag vs Iceberg head | sonnet | M | 4 | pod_registry | done |
| [pod_policy_api](features/pod_policy_api.md) | Pod policy compiler API: row filters and column masks compiled to load queries | sonnet | M | 5 | pod_registry, gov_tags | done |
| [seed_demo_config](features/seed_demo_config.md) | Demo configuration seeder (tags, contacts, channels, routes, SLAs, checks, consumers, budgets, products) | haiku | S | 4 | gov_tags, notify_api, freshness_sla, quality_checks, impact_analysis, teams, usage, chargeback_api, traffic_generator | done |

## Wave 4: Depth and UIs over finished APIs

Promotion import, rollout UI, tuning rules, replication drift/reconcile/UI, reliability console, NL-to-SQL UI and eval, pod fleet/policy/parity/audit, workflow history, gateway and CDC infrastructure.

| Task | Title | Model | Effort | Impact | Depends on | Status |
| --- | --- | --- | --- | --- | --- | --- |
| [tuning_advisor_rules2](features/tuning_advisor_rules2.md) | Tuning advisor rules R5-R9 (small files, JDBC pushdown, read/write ratio, snapshots, partition suggestions) | sonnet | M | 4 | tuning_advisor | done |
| [tuning_advisor_ui](features/tuning_advisor_ui.md) | Tuning advisor UI: findings, evidence, copy/apply | haiku | S | 3 | tuning_advisor, ui_shell, ui_components | done |
| [catalog_rollout_ui](features/catalog_rollout_ui.md) | Catalog rollout UI: wizard, live run timeline, charts, rollback | haiku | M | 4 | catalog_rollout_api, ui_shell, ui_components | done |
| [bundle_import_api](features/bundle_import_api.md) | Promotion bundle import: verify, plan (dry-run diff), secrets step, ordered apply, remote push | sonnet | L | 5 | bundle_export, environments, catalogs_admin_api | done |
| [bundle_import_ui](features/bundle_import_ui.md) | Promotion import UI: dropzone, plan table, secrets form, apply log, push | haiku | M | 4 | bundle_export, ui_shell, ui_components | done |
| [workflow_history_ui](features/workflow_history_ui.md) | Workflow history UI: Iceberg-backed version timeline, diff, restore | haiku | S | 3 | workflow_state_iceberg, workflow_ui | done |
| [repl_schema_drift](features/repl_schema_drift.md) | Replication schema drift detection and evolution | sonnet | M | 3 | repl_jobs | done |
| [repl_reconcile](features/repl_reconcile.md) | Replication reconciliation and hard-delete detection | sonnet | M | 3 | repl_jobs | done |
| [repl_ui](features/repl_ui.md) | Replication UI: sources, jobs, runs, drift and reconcile | sonnet | M | 4 | repl_jobs, catalogs_admin_ui, ui_shell, ui_components | done |
| [nl2sql_ui](features/nl2sql_ui.md) | NL-to-SQL chat panel | haiku | S | 4 | nl2sql_assistant, query_editor, ui_shell, ui_components | done |
| [nl2sql_eval](features/nl2sql_eval.md) | NL-to-SQL evaluation harness on tpch | haiku | M | 2 | nl2sql_assistant, ui_shell, ui_components | done |
| [pod_fleet_ui](features/pod_fleet_ui.md) | Pods fleet page: status, tables, snapshot lag | haiku | S | 3 | pod_registry, pod_freshness, ui_shell, ui_components | done |
| [pod_policy_sidecar](features/pod_policy_sidecar.md) | Sidecar: apply compiled select/filter policies at load time and report policy_version | sonnet | M | 4 | pod_policy_api, pod_reporter | done |
| [pod_parity_check](features/pod_parity_check.md) | Pod vs Trino parity validator at the pod's pinned snapshot | sonnet | M | 3 | pod_registry, pod_freshness | done |
| [pod_audit_ingest](features/pod_audit_ingest.md) | Pod audit/usage ingest and per-pod usage summary | haiku | M | 2 | pod_registry, pod_reporter | done |
| [reliability_ui](features/reliability_ui.md) | Reliability console: SLAs, checks, usage-ranked focus list, health leaderboard, products | sonnet | L | 4 | freshness_sla, quality_checks, usage, health_score, impact_analysis, ui_shell, ui_components | done |
| [gateway_router](features/gateway_router.md) | Optional trino-gateway workload router (dashboards/prod vs adhoc) across dev and prod clusters | sonnet | M | 2 | prod_env, workload_classifier | done |
| [repl_cdc_infra](features/repl_cdc_infra.md) | CDC infrastructure: Redpanda + Kafka Connect/Debezium profile and Trino kafka mounts | sonnet | M | 3 | source_dbs, catalogs_admin_api, infra_ops | done |

## Wave 5: Stretch

Air-gap bundle tooling and log-based CDC replication.

| Task | Title | Model | Effort | Impact | Depends on | Status |
| --- | --- | --- | --- | --- | --- | --- |
| [bundle_tools](features/bundle_tools.md) | Air-gap CLI (verify/inspect/import) and git-friendly unpack/pack/diff | haiku | M | 3 | bundle_export, bundle_import_api, ui_shell, ui_components | done |
| [repl_cdc](features/repl_cdc.md) | Log-based CDC replication worker (Kafka topic -> Iceberg MERGE, offsets after commit) | opus | L | 3 | repl_jobs, repl_cdc_infra | done |

## Wave 6: shared catalog toolkit

Persona: one platform engineer runs a single Trino instance with a shared, common catalog of ETL'd data used by many
client teams (1000+ tables, dbt models, managed MVs, direct-connection federation, many client tools). They need to see
what is trustworthy, what is hot or dead, what changes are coming, and keep the catalog under version control.

| Task | Title | Model | Effort | Impact | Depends on | Status |
| --- | --- | --- | --- | --- | --- | --- |
| [shared_catalog](features/shared_catalog.md) | Seeder: 24 schemas / 1011 objects, 10 cron MVs, dbt project + DAG, governance metadata, 90-day usage from 41 users and 16 tools (`scripts/seed/shared_catalog.py`, `demo_teams.py`, `releases.py`, manual `cleanup_test_data.py`) | sonnet | L | 5 | managed_mv_api, import_dbt, gov_tags, teams, chargeback_api | done |
| [catalog_as_code](features/catalog_as_code.md) | Catalog exported as deterministic JSON into a git repo: history, diff (incl. live), drift banner, zip download | sonnet | M | 5 | catalog_explorer_api, managed_mv_api, gov_tags | done |
| [releases](features/releases.md) | Planned releases: DDL / catalog-JSON change sets with plan, impact, owners, risk, approval, schedule (Calendar) and rollback | sonnet | L | 5 | schedules, sql_lint, impact_analysis, catalog_as_code | done |
| [mv_trust](features/mv_trust.md) | MV trust verdict with next refresh, proven cron refreshes, MV chips on the Calendar | sonnet | M | 5 | managed_mv_api, schedules, calendar | done |
| [dataset_heat](features/dataset_heat.md) | Hot/warm/cool/cold/dormant rating per object, traffic, cleanup candidates after N days with safety blockers | sonnet | M | 5 | api_events, usage, lineage, managed_mv | done |
| [usage_insights](features/usage_insights.md) | RBAC- and k-anonymity-safe IntelliSense from other users' usage (joins, filters, columns, tools) in the editor and on table pages | sonnet | M | 5 | api_events, teams, workflow_rbac, query_editor | done |
| [platform_metrics](features/platform_metrics.md) | Platform metrics dashboard: query plane, capacity plane, governance and platform, cross-plane | sonnet | L | 5 | api_events, cluster_overview, dataset_heat, teams | done |
| [catalog_explorer_api](features/catalog_explorer_api.md) (S9 addendum) | Quick win: schema browser for 1000+ tables (paged, faceted, heat/tags/owner chips) | sonnet | S | 4 | gov_tags, dataset_heat | done |
| [catalogs_admin](features/catalogs_admin.md) | Quick win: federation health columns (probe, failure rate, p95, pulled bytes, pushdown suspect) | haiku | S | 4 | connector_health | done |
| [connector_health](features/connector_health.md) (direct connections) | Quick win: direct-connection load by team/tool, heaviest federated queries, pushdown verdicts | sonnet | M | 4 | api_events, teams | done |
| [chargeback_api](features/chargeback_api.md) (S9 addendum) | Quick win: "real users only" report (platform/acceptance teams hidden), allocate_idle in the demo | haiku | S | 4 | chargeback_api | done |
| [explorer_search](features/explorer_search.md) (S9 additions) | Quick win: tag/owner/team/domain filters, certified-first ranking, type chips and paging | haiku | S | 4 | gov_tags | done |
| [freshness](features/freshness.md) (S9 update) | Quick win: stale-first, paged list with team/owner filters | haiku | S | 4 | gov_tags | done |
| [incidents](features/incidents.md) (at scale) | Quick win: team attribution, noise filter, summary buckets by kind/object/team | haiku | S | 4 | teams | done |
| [query_history](features/query_history.md) (S9 update) | Quick win: platform traffic excluded by default (`PLATFORM_EXCLUDE_SQL` in core/events.py) | haiku | S | 3 | api_events | done |
| [usage](features/usage.md) (S9 additions) | Quick win: usage by tool and team, grouped top tables, unused list with min-age filter | haiku | S | 4 | api_events, teams | done |

Deploy: the api service keeps 200 days of query_events (`CONSOLE_EVENT_RETENTION_DAYS=200`) so the 90-day history and
the 125-175 day dead tail survive, and mounts the named volume `catalog-git` at `/data` for the catalog git repo.

## Docker services added per wave

| Wave | File (profile) | Services | Memory |
| --- | --- | --- | --- |
| 0 | deploy/compose.yaml (core) | minio, iceberg-rest, trino (conf.d entrypoint, quiet healthcheck), postgres, api, ui | ~5.4G |
| 0 | deploy/services/alert-sink.yaml (always on) | mailpit (1025/8025), webhook-sink (8099) | 0.1G |
| 2 | deploy/services/source-dbs.yaml (sources) | src-postgres 5434, src-mysql 3307, src-gen | 0.8G |
| 2 | deploy/services/ollama.yaml (ai) | ollama 11434 + model pull | 6G |
| 2 | deploy/services/observability.yaml (obs) | prometheus, grafana | 0.5G |
| 2 | deploy/services/resource-groups.yaml (rg) | Trino resource-groups mount (restart) | 0 |
| 2 | deploy/services/marquez.yaml (marquez) | marquez-api, marquez-web 3001, marquez-db + listener mount | 1G |
| 3 | deploy/services/prod-env.yaml (prod) | trino-prod 8081, iceberg-rest-prod 8182, bucket init, env registration | 2G |
| 4 | deploy/services/gateway.yaml (gateway, needs prod) | trino-gateway 8090 | 0.3G |
| 4 | deploy/services/cdc.yaml (cdc) | redpanda, kafka-connect/debezium, Trino kafka mount | 1.5G |

Keep at most two optional profiles on at once on a 16GB laptop (`tc.sh up --profile` warns).

## Coverage matrix (wishlist ask -> tasks)

| Ask | Tasks | Note |
| --- | --- | --- |
| Use public Trino, latest version (484) | api_core, api_trino, api_events, trino_verify, infra_ops | Stack runs trinodb/trino:484; facts verified live and recorded in docs/trino-verified.md. |
| Build a Trino UI like the Starburst console | ui_shell, ui_components, query_editor, query_editor_api, catalog_explorer, catalog_explorer_api, iceberg_metadata, cluster_overview, query_history, query_detail, obs_dashboard, catalogs_admin_ui, resource_groups, settings, auth |  |
| Use Docker for additional services | infra_ops, source_dbs, llm_gateway, metrics_export, resource_groups, marquez_lineage, prod_env, gateway_router, repl_cdc_infra | One deploy/services/<id>.yaml per feature, profile-gated except the always-on alert sinks. |
| Manage the Starkey sidecar subtree and its integration with Trino Console | infra_ops, pod_trino_spike, pod_registry, pod_reporter, pod_freshness, pod_config_builder, pod_fleet_ui, pod_policy_api, pod_policy_sidecar, pod_parity_check, pod_audit_ingest | tc.sh sidecar-sync pull|push (remote ../starkey or TC_SIDECAR_REMOTE); only the orchestrator pushes, once per wave. |
| Demo data and synthetic traffic | seed_data, traffic_generator, source_dbs, seed_demo_config |  |
| Swarm verification after each wave | infra_ops, e2e_smoke, ci_github_actions |  |
| Ordered dependencies (a DAG) for SQL jobs | jobs_api, jobs_ui, schedules, dags, workflow_ui, dag_edge_inference, event_triggers |  |
| Visual workflow workbench | workflow_ui, workflow_dashboard, calendar, jobs_ui |  |
| Coordinated MV refresh | managed_mv_api, managed_mv_ui, mv_groups, dags, event_triggers | Native MVs are unsupported on Iceberg REST in 484; Trino Console MVs are versioned CTAS + CREATE OR REPLACE VIEW (verified). |
| Better import (Airflow DAGs, SQL files, dbt projects) | import_sql, import_dbt, import_airflow, sql_lint, dag_edge_inference |  |
| Workflow state that lives with the data, not on one cluster | workflow_state_iceberg, workflow_history_ui, bundle_export |  |
| Self-service workflows | jobs_api, jobs_ui, workflow_templates, workflow_rbac, iceberg_maintenance, teams, sql_lint, repl_ui |  |
| Observability for cron-scheduled MVs | refresh_history, managed_mv_api, schedules, incidents |  |
| Last refreshed on every MV and table (catalog browser, SQL, consumers) | freshness, managed_mv_api, catalog_explorer, freshness_sla, gov_comment_sync | information_schema cannot be extended; exposed as postgres.console_public.console_freshness, COMMENT tails and badges. |
| Iceberg metadata UI | iceberg_metadata, catalog_explorer, iceberg_maintenance |  |
| Storage growth trends (bucket, catalog, schema, table) | storage_growth, storage_bucket_usage |  |
| Built-in dashboards | obs_dashboard, cluster_overview, query_history, workflow_dashboard, metrics_export |  |
| Alerting to the owning team | notify_api, notify_ui, incidents, teams, gov_tags |  |
| Visual dependency map | lineage, lineage_ui, marquez_lineage |  |
| Per-user workload profile | user_profile, query_history, query_detail |  |
| Anomaly detection on query runtime | anomalies, traffic_generator |  |
| Cost by query and by compute | cost_model, cost_alerts, chargeback_api | Allocation model with explicit unallocated capacity; compute dimension = catalog and resource group. |
| Chargeback by team or group | chargeback_api, chargeback_ui, teams, cost_alerts | Group = clientInfo 'group' mapping; Trino groups stay empty without a group provider. |
| Workload type breakdown (know when a dashboard or production app is affected) | workload_classifier, workload_impact |  |
| Usage analytics for published data | usage |  |
| Subscribe to upstream failures | subscriptions, incidents, lineage, notify_api |  |
| Impact analysis on failure | impact_analysis, lineage_ui, reliability_ui |  |
| Freshness SLAs | freshness_sla, notify_api, reliability_ui |  |
| Focus quality where usage is highest | usage, quality_checks, reliability_ui |  |
| Health score per table / data product | health_score, usage, reliability_ui |  |
| Query workshop to code | code_snippets |  |
| Smarter autocomplete | autocomplete, usage, query_editor, explorer_search |  |
| Personal query profile (one click to a scheduled check) | user_profile, profile_to_check, quality_checks |  |
| Calendar view for schedules | calendar, schedules |  |
| Config tuning suggestions | tuning_advisor, tuning_advisor_rules2, tuning_advisor_ui, resource_groups, settings |  |
| Live config rollout with automatic rollback | catalogs_admin_api, catalogs_admin_ui, connector_health, catalog_rollout_api, catalog_rollout_ui | No ALTER CATALOG SET PROPERTIES in 484: canary catalog, then DROP+CREATE with automatic rollback. |
| Environment promotion (catalog, schema, MV set, job set and permissions; including air-gapped) | environments, bundle_export, bundle_import_api, bundle_import_ui, bundle_tools, prod_env, teams, workflow_rbac, schedules, quality_checks, freshness_sla, notify_api | Permissions = Trino Console teams + workflow_rbac grants providers; Trino engine access control is deferred. UAT = second copy of the prod_env profile. |
| Portable business logic | business_logic, bundle_export, bundle_import_api, bundle_tools |  |
| Producer and contact tags on any object, with AI filling gaps | gov_tags, gov_inventory, gov_owner_inference, gov_ai_fill, gov_metadata_ui, gov_comment_sync, gov_coverage, gov_metadata_import, llm_gateway |  |
| Contacts that drive alerts | notify_api, gov_tags |  |
| Track sensitive data after it is read (flag broader-audience dashboards and apps) | gov_sensitive_reads, gov_tag_propagation, gov_audience_flagging, impact_analysis, auth | Identity is only trustworthy with auth_mode=session (auth feature). |
| Embedded data pod for applications | pod_trino_spike, pod_registry, pod_reporter, pod_freshness, pod_fleet_ui, pod_config_builder, pod_policy_api, pod_policy_sidecar, pod_parity_check, pod_audit_ingest |  |
| Managed, incremental replication from other warehouses into Iceberg | catalogs_admin_api, source_dbs, repl_jobs, repl_schema_drift, repl_reconcile, repl_ui, repl_cdc_infra, repl_cdc |  |
| Connector that pushes work to Databricks serverless SQL | connector_spikes | Spike decides: a pushdown connector is a Java SPI plugin (deferred); a repl_jobs source type via databricks-sql-connector or a Delta/Unity read path if the spike succeeds. |
| NL to SQL on Trino (trino-smol-agent, ai-functions) | llm_gateway, nl2sql_context, nl2sql_assistant, nl2sql_ui, nl2sql_eval, connector_spikes |  |
| RustLake prototype ideas (DAG scheduler, dbt-style transforms, query history, workload-type SQL router, adaptive partitioning) | dags, import_dbt, lineage, query_history, workload_classifier, gateway_router, tuning_advisor_rules2 | Router = optional trino-gateway profile over dev+prod clusters; adaptive partitioning = tuning rule R9. |

## Deferred

- Native Trino materialized views and refresh_schedule on the Iceberg REST catalog (unsupported in 484): replaced by managed_mv (versioned CTAS + CREATE OR REPLACE VIEW) and schedules.
- In-place catalog edits (ALTER CATALOG SET PROPERTIES, CREATE OR REPLACE CATALOG, SHOW CREATE CATALOG unsupported): DROP+CREATE with rollback and canary rollout instead.
- Engine-level enforcement of tags, row filters and masks via Trino OPA/Ranger/file access control (plugins present, needs config + restart, not verified): Trino Console enforces at API/parse level; pods enforce at load time.
- Databricks serverless SQL pushdown connector (Java SPI plugin): scope decided by connector_spikes; at most a replication source type.
- Literal information_schema.last_refreshed column and custom Iceberg table properties as tags (extra_properties rejects custom keys): Postgres view + COMMENT tails instead.
- Iceberg branches/tags for workflow state (CREATE BRANCH unsupported in 484): snapshot time travel used instead.
- Exact dollar cost per query: allocation model with an explicit unallocated-capacity row only.
- Automatic discovery of BI end-user audiences: manual consumer registry (impact_analysis) until BI-tool API integrations exist.
- Executing dbt Jinja/macros/packages or arbitrary Airflow Python: importers use compiled manifests and static AST only.
- Embedding Trino's built-in /ui/api and /metrics (401 without UI login): console rebuilt from /v1/*, system tables and query_events; deep links to /ui only.
- SSO (OIDC/LDAP) and Trino-side authentication: the auth feature adds local users/sessions; header identity remains the dev default.
- Multi-node Trino and fault-tolerant execution on a laptop stack.
- Nitro/Torin engines and Starburst-only features (Open questions): out of scope for an OSS Trino 484 build.

## Decisions on the wishlist's open questions

- **SEP, Galaxy or both?** Neither: Trino Console targets OSS Trino 484 and reproduces SEP (dynamic catalogs, MVs) and Galaxy (SQL jobs, quality checks, lineage, cost) behaviour where the engine allows.
- **Team cost and chargeback view:** built now (cost_model, chargeback) instead of waiting for Starburst FinOps.
- **Nitro early access:** out of scope (engine-level).
- **'Better import' scope:** all three -- SQL files, dbt compiled manifests, Airflow DAGs (static AST).
- **Databricks:** decided by connector_spikes (Delta/Unity read path vs replication source vs deferred Java connector).

## Critic issues -> resolution

| Issue | Resolution (task) |
| --- | --- |
| completed_seq commit-order gap | single writer + advisory xact lock, core/watermark.py (api_events) |
| FQN not frozen | sqlsafe.fqn/strip_meta_suffix, ingest emits canonical fqns (api_trino, api_events) |
| Dependency installation not owned | pyproject/package.json supersets + per-feature requirements.txt (api_core, ui_shell) |
| run.finished only from jobs/dags | core.runs.finish contract; checks, repl, cdc, mv publish; schedules times out stale fires |
| Postgres catalog exposes Trino Console tables | console/console_public schemas + trino_reader role (api_core, infra_ops) |
| seed graph vs --break / adoption | marts seeded as `<name>__v1` + view; kpi_exec_summary reads stg directly (seed_data, managed_mv_api) |
| Catalog secrets across envs | literal-secrets policy + bundle secrets step (catalogs_admin_api, bundle_import_api) |
| Failed writes without output_table | sqlglot fallback, run.finished outputs, per-output run_failed incidents (api_events, incidents, subscriptions) |
| No demo configuration | seed_demo_config + traffic scenarios (seed_demo_config, traffic_generator) |
| Bundle portability, comment tails | name references, generated objects skipped, managed_fqns excluded, core/comments.py |
| UI slots, routes, 404 sniffing, nav sprawl | canonical SLOTS, TableExtensionsView, collision test, catalogs/* route, parent nav, useFeatureInstalled (ui_shell) |
| Trailing-slash redirects | redirect_slashes=False + root aliases + proxy_redirect off |
| Wave 0 too large / serial | api_core split in 3, ui split in 2; infra acceptance static, full verify at the gate |
| Compose wiring, Trino config ownership | paths relative to deploy/, conf.d/listeners entrypoint, mailpit always on (infra_ops) |
| Shared stack collisions | worktrees, local uvicorn, test schemas, scratch_<id>, integration cap, integrator-only rebuilds |
| Model fit | hub contracts and parsers moved to sonnet; full-stack L tasks split into _api/_ui |
| Unverified Trino behaviours | verified live (see above) + trino_verify for the rest |
| Late top-5 engines / spikes | jobs, schedules, incidents in wave 1; impact, sensitive reads, nl2sql_context, connector_health in wave 2; spikes in wave 1 |
| Load order | Feature.requires/optional + topo-sorted loader |
| Internal crawl pollution | `internal` column, watermark excludes it, meta_tables split |
| Freshness counts maintenance | operation filter + ALTER TABLE EXECUTE excluded |
| Promotion lacks schedules/checks/SLAs/permissions | providers on schedules, quality_checks, freshness_sla, teams, workflow_rbac, notify |
| Console parity (DDL, operators, resource groups, auth) | catalog_explorer_api DDL, query_detail operators, resource_groups, auth |
| Identity unverified | auth feature (session mode) + banners in header mode |
| Notify config duplicated | notify_channels sole delivery config; teams auto-get an inapp channel |
| repl_reconcile SQL bug | bitwise_and bucket + bitwise_xor_agg (verified) |
| jobs session | jobs_versions.session + SET SESSION carry-over |
| Sidecar sync | ../starkey or TC_SIDECAR_REMOTE, orchestrator-only push, sequenced reporter ownership |
