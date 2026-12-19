# shared_catalog: a 1000+ object shared catalog and 90 days of usage for the demo

| Field | Value |
| --- | --- |
| Wave | S9 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | yes |
| Depends on | [managed_mv_api](managed_mv_api.md), [import_dbt](import_dbt.md), [gov_tags](gov_tags.md), [api_events](api_events.md), [schedules](schedules.md) |
| Depended on by | the S9 workload/usage/catalog-hygiene demos |
| Sections | seed data (no API or UI of its own) |

**Persona:** one platform engineer runs a single Trino/Starburst instance whose shared catalog of ETL'd data is used by many client teams
(1000+ tables, dbt models, managed MVs, federated tables with pushdown to source databases) from many different tools. The demo data must
look like that estate so trust, hot/cold, upcoming-change and version-control views have something real to show.

**Owns paths** (edit nothing else):

- `scripts/seed/shared_catalog.py` (seeder; not named `seed_*`)
- `scripts/seed/tests/test_shared_catalog.py`
- `api/tests_acceptance/test_s9_shared_catalog.py`
- one additive hook in `scripts/tc.sh seed --demo` (runs the seeder after `demo_workflows.py`)

## What it builds (all idempotent, matched by name)

- **Schemas:** 8 domains (sales, finance, marketing, supply, product, hr, support, logistics) x 3 layers = 24 schemas `<domain>_raw|_stg|_mart`
  in `iceberg`, plus `dbt_shared` (dbt project) and `federated` (only when the sources profile is up).
- **Objects (1011):** per schema 42. `raw` = small CTAS slices of `tpch.tiny` (`mod(key, n) = k`, original column names so join keys are real);
  `stg` = views (55%) or tables over raw (cleaned column subset); `mart` = aggregations over stg (72% tables, 28% views, 22 templates:
  revenue_by_day, segment_summary, shipmode_mix, customer_orders, part_sales, ...). Overall ~72% tables, ~28% views (+ MVs and dbt on top).
  Names: `<entity>_<variant>` (raw, stg) and `<entity>_<template>_<variant>` (mart), e.g. `iceberg.sales_mart.orders_revenue_by_day_emea`.
- **Roles (deterministic):** 14 `hot` marts (certified tag, top of the Zipf ranking); 48 `abandoned` raw/stg objects (every
  `*_legacy` variant: no reads in 120+ days, last read 125-175 days ago); 3 `huge_cold` tables `<finance|supply|logistics>_raw.lineitem_history_xl`
  (1.2M rows each, one read 62-80 days ago); ~8% `cooling` (reads stopped 30-85 days ago); ~12% `new` (first read 10-60 days ago).
- **10 managed MVs** through `POST /api/v1/managed_mv/mvs` with their own cron and owner/team: `finance_mart.mv_revenue_15m` (`*/15`),
  `support_mart.mv_order_status_10m` (`*/10`), `sales_mart.mv_pipeline_hourly` (`0 * * * *`), `product_mart.mv_part_demand` (`0 */4 * * *`),
  `marketing_mart.mv_segment_ltv_daily` (`0 6 * * *`), `supply_mart.mv_supplier_scorecard` (`30 2 * * *`), `logistics_mart.mv_shipmode_daily`
  (`15 3 * * *`), `hr_mart.mv_headcount_weekly` (`0 7 * * 1`), plus two on-demand (`finance_mart.mv_ar_aging`, `sales_mart.mv_top_accounts`).
  Write grants are added per team; each MV is refreshed once so `live_version` is set.
- **dbt:** a compiled v12 manifest (project `shared_dbt`: 3 staging views, 1 ephemeral, 6 tables, 1 incremental, 5 tests) imported with
  `POST /api/v1/import_dbt/apply` into schema `dbt_shared`, DAG `shared_dbt_nightly`, schedule `0 3 * * *`, first run triggered. Skipped when
  a batch for the project exists.
- **Federated:** if `SHOW CATALOGS` has `src_pg` / `src_mysql` (compose profile `sources`), views `iceberg.federated.<pg|mysql>_<table>` are created
  over them (direct connection with pushdown). When the profile is down this is skipped with a log line (current state: skipped).
- **Governance:** schema-level contacts (inherited) for every schema; per-object contacts (owner, team, oncall, support_channel) and tags
  (domain, layer, tier bronze/silver/gold, source_system, contains_pii on customer data, certified on hot marts) for ~86% of objects; the rest
  inherit from the schema only. Raw/stg belong to `data-eng`, marts to the domain's business team.
- **Usage backfill (default 20000 queries, `--queries N`):** deterministic completed-event bodies POSTed to `/api/v1/events/trino` (one POST
  per query; created events are not needed, retries on 503). 41 users in 12 teams (analytics, finance, marketing, data-eng, product, supply-chain,
  hr-analytics, support-ops, sales-ops, data-science, exec-reporting, platform), 16 tools as `source` (superset, tableau, looker, powerbi, metabase,
  dbt, airflow, dagster, jupyter, python-trino, trino-cli, datagrip, dbeaver, prod-app, grafana, excel-odbc), tagged `team:x`, `app:tool`, `prod`
  and the seed marker `seed:shared_catalog`. Popularity is Zipf (exponent 1.15) on a layer-biased rank, weighted per team by domain/layer affinity;
  BI tools favour aggregates over marts, dbt/airflow/dagster run at night on raw/stg, prod apps do point lookups, notebooks/CLIs join and explore;
  weekdays 4x weekends, mild growth toward today, office-hour curve. ~2% failed queries (COLUMN_NOT_FOUND).
  SQL is real and executes on Trino (200 sampled generated statements ran without error): `SELECT ... FROM a l JOIN b r ON l.custkey = r.custkey
  WHERE <date range / status / segment / numeric filter> GROUP BY ... ORDER BY ... LIMIT`, joins only on real tpch keys (orders.custkey=customer.custkey,
  lineitem.orderkey=orders.orderkey, lineitem.partkey=part.partkey, lineitem.suppkey=supplier.suppkey, partsupp.partkey=part.partkey,
  partsupp.suppkey=supplier.suppkey, customer/supplier.nationkey=nation.nationkey). `metadata.tables` lists the view chain and the physical
  tables; `ioMetadata.inputs` lists the physical tables (views expanded) with the columns read, so `input_tables` is populated.

## Usage
`python scripts/seed/shared_catalog.py [--api URL] [--queries N] [--skip-events|--skip-mvs|--skip-dbt|--skip-metadata] [--force-events] [--dry-run]`;
`scripts/tc.sh seed --demo` runs it. A second run only re-applies metadata (events are skipped once >= 90% of `--queries` tagged events exist).

## Acceptance (`api/tests_acceptance/test_s9_shared_catalog.py`)
- [ ] >= 1000 objects in the 24 domain schemas, 60-80% tables, 18-40% views.
- [ ] 10 managed MVs, all with `live_version`, >= 6 teams, >= 8 cron schedules incl. `*/15`, hourly and daily.
- [ ] dbt project `shared_dbt` applied (>= 6 MVs, >= 8 DAG edges) and DAG `shared_dbt_nightly` exists.
- [ ] Effective contacts match owner/team on sampled objects; schema-inherited objects report `inherited_from` = the schema.
- [ ] >= 15000 tagged events, >= 38 distinct users, all 16 tools, joins with `input_tables` populated.
- [ ] Hot marts have many reads, abandoned tables none in the last 100 days, huge-cold none in 55 days (older tail visible only with retention >= 200d).

## Caveats and shared-file requests
- **Event retention:** `event_retention_days` defaults to 30 and the core purges hourly; 90-day history needs `CONSOLE_EVENT_RETENTION_DAYS=200`
  on the api service (deploy/compose.yaml, foundation-owned). Without it events older than 30 days disappear within the hour and the abandoned-table
  tail (125-175 days) is never visible.
- Ingest is a single writer: ~55 events/s, so 20000 queries take about 6 minutes. Everything else (1011 objects) takes about a minute.
- The seeder never writes to the seeded tables after creation, so freshness for raw/stg/mart objects reflects creation time; MVs and the dbt DAG refresh live.
