# Starburst feature wishlist

Dec 16, 2026 · @Syed

## Summary

We run Starburst as a shared data platform. The top asks are native SQL orchestration with dependencies, freshness alerts people can subscribe to, and per-team cost chargeback. Each one would let us drop tooling we built ourselves.

The five asks with the most impact:

1. **SQL job DAGs.** Run SQL jobs and MV refreshes in a dependency order, so Airflow no longer has to start containers only to run SQL.
2. **Freshness and failure subscriptions.** Show when each table or MV last refreshed, and let anyone who depends on it subscribe to failures upstream.
3. **Cost attribution and chargeback.** Show compute cost by query, user, team and workload, with a chargeback model.
4. **Workload intelligence.** Profile each user's queries and flag anomalies, and show whether a query powers ad hoc work, a dashboard, a workflow or a production app.
5. **Environment promotion and live config.** Promote catalogs, schemas, MVs and jobs from dev to UAT to prod, and change connector config without restarting the cluster.

## Where Starburst is today

Starburst's 2026 releases cover only part of this list. Lineage, Iceberg table health, scheduled MV refresh, SQL-defined catalogs and an AI assistant (AIDA) all exist in some form. Native SQL DAGs, freshness subscriptions and safe live config rollout do not.

- Dec 2, 2026 — Starburst Nitro (vectorized engine, private preview early 2027); Torin GPU engine GA.
- May 28, 2026 — Enterprise Intelligence Platform: AIDA GA with MCP, Automatic Metadata Enrichment GA, Data Products as Code preview, Icehouse LakeOps (Iceberg maintenance + table health).
- Feb 2025 (SEP 468-e) — Dynamic catalog management preview (`CREATE`/`ALTER`/`DROP CATALOG` without restart).
- Galaxy — lineage, data quality checks, schema change monitoring.
- Coming: FinOps cost & usage view by team/workload/query type with chargeback (webinar Feb 4, 2027).

## 1. Orchestration and SQL jobs

Today: SEP MVs refresh on cron, `refresh_interval` (5 min min), or manually; no MV-to-MV chains. Galaxy SQL jobs run up to 10 statements in order, retry once, then pause and notify; no dependencies between jobs.

Asks:
- **Ordered dependencies (a DAG) for SQL jobs.** "Run C after A and B succeed," like Airflow. Removes Airflow containers that start up only to run a query.
- **Visual workflow workbench.** Show which queries run in what order, what each waits on, what must finish before the next MV refresh.
- **Coordinated MV refresh.** Four MVs each read different sources; a fifth combines them and refreshes only after all four succeed. It holds, and says why, if any fails.
- **Better import.** Bring in existing job definitions (Airflow DAGs, SQL files, dbt projects) instead of rebuilding by hand.
- **Workflow state that lives with the data, not on one cluster.** Versioned workflow definitions and run history in object storage or Starburst schemas (like Iceberg table history). Any cluster can run a workflow; step back and forth through history.
- **Self-service workflows.** Once a source is added, other teams build and run their own workflows without platform tickets.

## 2. Observability

Today: MV last refresh only visible via `EXPLAIN`/event listener; `failed_refresh_limit` pauses refreshes. Galaxy has lineage, Icehouse LakeOps table health, notifications (in-app, email, Slack). SEP sends OpenLineage events.

Asks:
- **Observability for cron-scheduled MVs** — run history, durations, failures for every scheduled refresh in one view.
- **"Last refreshed" on every MV and table** — in catalog browser, `information_schema`, and to consumers.
- **Iceberg metadata UI** — browse snapshots, files, partitions, history without hand-querying `$snapshots`/`$files`.
- **Storage growth trends** — per bucket, catalog, schema, table over time.
- **Built-in dashboards** — jobs, refreshes, failures, growth in one in-product view. Easy win.
- **Alerting to the owning team** — cluster/job failures routed to the right team's channel.
- **Visual dependency map** — link MVs and tables automatically, show broken flows and where; click to see what an MV is built from.

## 3. Workload intelligence and cost

Today: SEP Insights shows queries with user/group; cost estimate is whole-cluster from a vCPU-hour price. Galaxy: daily cost by cluster; 30-day query history table incl. client tool.

Asks:
- **Per-user workload profile** — what they run, when, how often, compute used.
- **Anomaly detection on query runtime** — flag much slower/faster than usual with likely cause: data growth, plan change, queueing, connector latency.
- **Cost by query and by compute** — which queries, users, jobs drive spend.
- **Chargeback by team or group.** One of the biggest asks.
- **Workload type breakdown** — ad hoc / dashboard / scheduled workflow / production app, from client source and tags. Know immediately when a dashboard or prod app is affected.
- **Usage analytics for published data** — most-queried tables and data products over time ("what's selling in our bazaar").

## 4. Data reliability (SRE for data)

Today: Galaxy has SQL data quality checks and schema change monitoring. No documented way for consumers to subscribe to upstream refresh failures.

Asks:
- **Subscribe to upstream failures** — if a table I depend on (via my view/MV) fails to refresh, I'm notified automatically; notifications follow lineage.
- **Impact analysis on failure** — list downstream views, MVs, dashboards, apps and owners.
- **Freshness SLAs** — e.g. "updated by 6 AM daily"; alert owner and subscribers when missed.
- **Focus quality where usage is highest** — rank checks/on-call attention by most-queried tables.
- **Health score per table / data product** — freshness + quality checks + failures + usage in one visible signal.

## 5. Developer experience

Today: autocomplete in SEP/Galaxy editors; Galaxy saved/shared queries; scheduling via preset or cron.

Asks:
- **Query workshop to code** — once a query works, offer a snippet to run it from Python, JDBC, dbt or an app.
- **Smarter autocomplete** — suggest tables/columns ranked by popularity.
- **Personal query profile** — queries a user runs almost daily; one click to turn one into a scheduled check.
- **Calendar view for schedules** — when jobs/refreshes run, overlaps, what's next.

## 6. Platform operations

Today: dynamic catalogs (`CREATE/ALTER/DROP CATALOG`) in preview; some connectors unsupported. Data Products as Code: YAML export/import, data products only.

Asks:
- **Config tuning suggestions** — from connector config + slow queries, suggest specific changes (limits, pool sizes).
- **Live config rollout with automatic rollback** — roll out connector config without restart; watch like a canary; on errors switch that connector back or off automatically.
- **Environment promotion** — export catalog, schema, MV set, job set and permissions from dev/UAT as one bundle; import into prod, even air-gapped. Built-in promotion across environments.
- **Portable business logic** — export/import makes it safe to keep business logic in the platform.

The restart problem comes from `catalog.management=static`; dynamic catalogs address it.

## 7. Governance and metadata

Today: AI-written descriptions (AIDA enrichment) for data products; owners only in data product YAML.

Asks:
- **Producer and contact tags on any object** — catalogs, schemas, tables carry owner, producing team, on-call contact, support channel; AI fills gaps.
- **Contacts that drive alerts** — route failure/freshness alerts (sections 2 and 4) using those tags.
- **Track sensitive data after it's read** — log/report which client tools and service accounts read sensitive-tagged columns and how many rows; ideally flag when tagged data feeds a broader-audience dashboard or app.

## 8. Bigger product ideas

### Embedded data pod for applications
A pod in the app's environment acting as a Starburst client: handles auth, provides a scoped database quickly, possibly mixing local and cluster compute. Hard parts: row filters/masks must hold in the local copy, cache freshness, OSS engine support, version drift, egress. Best for read-heavy, low-latency, isolated governed slices. **This is the `sidecar/` (dlsidecar) in this repo.**

### Moving data efficiently between warehouses
Managed, incremental replication from other warehouses into Iceberg (beyond federation and one-off CTAS). Also: a connector that pushes work to Databricks serverless SQL instead of reading S3 + Unity Catalog.

### Our own prototypes
- RustLake (github.com/javaids33/Trino-Adaptive-Partitioning-Tool): single Rust binary with DAG scheduler, dbt-style transforms with lineage, workload-type SQL router, query history.
- trino-smol-agent, trino-ai-functions-example: NL → SQL on Trino.

## Open questions
- SEP, Galaxy or both? Which SEP version?
- Release status/demo of team cost & chargeback view.
- Nitro private preview early access?
- "Better import" scope: Airflow DAGs, SQL files or dbt projects?
- Databricks note: push work to Databricks serverless SQL vs. S3 + Unity Catalog?
