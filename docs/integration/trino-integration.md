# Integrating Trino Console features into Starburst and Trino

Trino Console runs on the **stock, unmodified `trinodb/trino:484` image**. The repo has no Java, no fork and no custom plugin. Every feature sits outside the engine and reaches it through interfaces Trino already ships:

- the built-in **HTTP event listener**, which posts every query-created and query-completed event to the console API (`/api/v1/events/trino`);
- **dynamic catalogs** (`catalog.management=dynamic`, `CREATE`/`DROP CATALOG`);
- the **client REST protocol** (`/v1/statement`), `system.runtime.*` tables and Iceberg metadata tables (`$snapshots`, `$files`, ...);
- standard connectors (Iceberg REST, PostgreSQL, TPC-H/DS, Kafka) and optional built-in plugins (OpenLineage listener, DB-backed resource groups).

That makes the features portable today, but some wishlist items had to be built around engine gaps. This document describes how to move each feature into the place it belongs, from least to most invasive.

## Recommended route: three layers

### 1. Keep the control plane as a service (Galaxy/SEP side, no engine change)

Orchestration and product workflow belong next to the engine, not inside it. These features have no natural engine home and should become a Starburst service with its own UI:

- SQL jobs, DAGs with hold-until-fresh, schedules, calendar, workflow history, RBAC, importers (SQL, dbt manifests, Airflow AST)
- freshness tracking and SLAs, incidents, notifications routed by owner tags, upstream-failure subscriptions, impact analysis, health scores
- cost model, chargeback with budgets, cost alerts, workload classification, anomaly detection, usage analytics, per-user profiles, tuning advisor
- governance metadata (tags, contacts, AI gap-fill, coverage), sensitive-read reports, audience flagging
- promotion bundles (signed export, dry-run plan, air-gapped CLI) and canary catalog rollout
- the Starkey sidecar registry, policy compiler and parity checks

In Starburst terms this is the same shape as Insights or the Galaxy control plane: a service fed by engine telemetry that calls the engine as a client. The code in `api/console_api/features/*` maps onto it feature by feature. Each feature already has a spec (`docs/features/<id>.md`), tests, and a live acceptance test per wishlist ask (`api/tests_acceptance/`).

### 2. Move engine-facing pieces into SPI plugins (no fork, ships in SEP's plugin directory)

Trino 484's `io.trino.spi.Plugin` exposes these factories (checked from `trino-spi-484.jar` in the stock image): event listeners, system access control, catalog store, connectors, resource-group and session-property configuration managers, password/header/certificate authenticators, group providers, functions and language function engines, exchange and spooling managers. Five plugins would replace the workarounds the console uses today:

| Plugin (SPI) | Replaces today | Gains |
| --- | --- | --- |
| **Event listener** (`EventListenerFactory`: `queryCreated`, `queryCompleted`) | HTTP event listener posting JSON to the API | In-process, buffered, no lost events while the API restarts; direct access to column lineage (`OutputColumnMetadata`) and routine metadata; adds the console's request id and workload tags without client cooperation. |
| **Access control** (`SystemAccessControlFactory`; row filters and masks via `ViewExpression`) | Governance enforced only at the API and in Starkey pods; engine enforcement was deferred | Tags (`sensitivity=pii`, team grants) enforced for every client, including JDBC and BI tools that bypass the console. Trino also ships an `opa` plugin; the wave 6 `engine_opa` spec uses it as the no-code first step. |
| **Catalog store** (`CatalogStoreFactory`: `getCatalogs`, `addOrReplaceCatalog`, `removeCatalog`) | `DROP` + `CREATE CATALOG` with a rollback path, because SQL has no `ALTER CATALOG ... SET PROPERTIES` | Versioned catalog definitions become the engine's own source of truth. Canary rollout and rollback swap a definition in place instead of dropping a live catalog. Promotion bundles import straight into the store. |
| **System connector** (`ConnectorFactory`) | Freshness and run state visible in SQL only through the PostgreSQL catalog over `console_public` views | `SELECT * FROM console.freshness.tables`, `console.workflows.runs` and `console.incidents.open` as first-class Trino tables. This is the wishlist's "last refreshed in `information_schema`" without changing `information_schema`. |
| **Resource groups / session properties** (`ResourceGroupConfigurationManagerFactory`, `SessionPropertyConfigurationManagerFactory`) | DB-backed resource groups edited by the console, plus a separate trino-gateway profile for routing | The workload classifier (ad hoc, dashboard, workflow, prod app) selects resource groups and session defaults inside the engine. Dashboards and prod apps get protected queues on one cluster. |

Auth follows the same pattern: a `GroupProviderFactory` that maps users to console teams gives chargeback and RBAC the same groups the engine enforces. SSO uses Trino's existing OAuth2 support plus the console's OIDC login (wave 6 `sso_oidc`).

### 3. Contribute engine gaps upstream to trinodb/trino

Some items cannot be done well from outside. They should be raised as upstream issues and pull requests so they reach OSS Trino and then SEP. Check each against current Trino master first, because the engine moves quickly:

1. **Materialized views on the Iceberg REST catalog.** The SPI already has a complete MV contract on `ConnectorMetadata` (create/refresh/drop, `getMaterializedViewFreshness`, `delegateMaterializedViewRefreshToConnector`). In 484 the Iceberg connector rejects MVs on the REST catalog, which is why the console builds managed MVs as a versioned CTAS plus a view swap. With native support, managed MVs map onto real MVs, and freshness comes from the engine. DAGs and holds stay in the control plane.
2. **`ALTER CATALOG ... SET PROPERTIES` and `SHOW CREATE CATALOG`.** The catalog store already supports `addOrReplaceCatalog`; this exposes it in SQL with the same access checks. It is what the wishlist's "change connector config without restarting" really needs.
3. **MV-to-MV refresh ordering.** Native MVs refresh independently. Coordinated refresh ("the fifth MV refreshes only after all four succeed, and holds with a reason") is a scheduler concern. Keep it in the control plane and use the engine's freshness API to drive it.
4. **Iceberg branches and tags in DDL**, for workflow state that steps back and forth like table history. The console uses snapshot time travel instead.

## Mapping by wishlist section

| Wishlist section | Control-plane service | SPI plugin | Upstream engine change |
| --- | --- | --- | --- |
| 1. Orchestration and SQL jobs | jobs, dags, schedules, managed_mv, mv_groups, importers, workflow history, RBAC | event listener (run telemetry) | Iceberg REST MVs |
| 2. Observability | freshness, refresh history, lineage, incidents, notify, dashboards, storage growth, Iceberg metadata UI | event listener; system connector for freshness tables | MV freshness from engine |
| 3. Workload intelligence and cost | cost model, chargeback, workload classifier, anomalies, usage, user profiles | event listener; resource groups and session properties | none |
| 4. Data reliability | SLAs, checks, subscriptions, impact analysis, health score | system connector | none |
| 5. Developer experience | editor, autocomplete, snippets, SQL lint, NL to SQL | functions (optional, `ai-functions` exists) | none |
| 6. Platform operations | tuning advisor, catalog rollout, environments, promotion bundles | catalog store | `ALTER CATALOG` |
| 7. Governance and metadata | tags, contacts, AI fill, coverage, sensitive reads, audience flags | access control (or OPA); group provider | none |
| 8. Starkey sidecar, replication, Databricks | pod registry, policy compiler, replication and CDC jobs | connector (Databricks source, if pushdown is wanted) | none |

## Suggested order for Starburst

1. Adopt the control plane as a service on SEP and Galaxy as-is. It needs nothing beyond the HTTP event listener and dynamic catalogs, both already in SEP.
2. Ship the event listener and system connector plugins. They carry little risk, are read-only, and remove the main operational weak spots (lost events, freshness only visible through PostgreSQL).
3. Ship the catalog store plugin, then switch catalog rollout and promotion to it.
4. Turn on engine enforcement: OPA config first, then a dedicated access-control plugin if needed.
5. In parallel, raise the Iceberg REST MV and `ALTER CATALOG` changes upstream, and migrate managed MVs to native MVs when they land.

The demo video in [docs/demo/](../demo/) shows the main features and protections on the stock 484 engine. The live acceptance suite in `api/tests_acceptance/` (one or more tests per wishlist ask, run with `pytest -m acceptance`) exercises each feature against the running stack.
