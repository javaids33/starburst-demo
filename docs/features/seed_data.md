# seed_data: Seed warehouse and a managed-MV-ready view/mart dependency graph

| Field | Value |
| --- | --- |
| Wave | 0 |
| Model | haiku |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | none |
| Depended on by | traffic_generator |
| Sections | platform |

**Wishlist asks fulfilled:** Demo data for every feature

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `scripts/seed/seed_warehouse.py`
- `scripts/seed/seed_graph.py`
- `scripts/seed/reset.py`
- `scripts/seed/common.py`
- `deploy/seed/graph/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Idempotent demo data via Trino HTTP at localhost:8080 (X-Trino-User: seed, X-Trino-Source: starkey-internal).
Python stdlib + httpx; no API needed.

## seed_warehouse.py
CREATE SCHEMA IF NOT EXISTS iceberg.tpch_raw, iceberg.tpcds_raw. CTAS the 8 tpch.tiny tables (orders partitioned by
month(orderdate), lineitem by month(shipdate)); tpcds.tiny store_sales, customer, item, date_dim, store. Skip existing
(information_schema). COMMENT ON TABLE/COLUMN descriptions. iceberg.tpch_raw.orders_events with 3 INSERT batches
(>= 3 snapshots). ALTER TABLE lineitem EXECUTE optimize. `--scale sf1` copies sf1.

## seed_graph.py (applies deploy/seed/graph/NN_*.sql in order)
- iceberg.stg views: stg_orders, stg_customers, stg_lineitem.
- iceberg.marts in managed-MV layout: physical `<name>__v1` CTAS + view `<name>` AS SELECT * FROM `<name>__v1`
  for mart_daily_revenue, mart_customer_ltv, mart_supplier_perf, mart_slow (heavy cross join with LIMIT).
  (managed_mv adopts these without renames; Trino 484 REST supports CREATE OR REPLACE VIEW and RENAME, verified.)
- iceberg.kpi views: kpi_revenue_by_region (reads stg_orders + stg_customers), kpi_top_customers (mart_customer_ltv),
  kpi_exec_summary (reads stg_orders AND mart_customer_ltv -> diamond).
- COMMENT ON VIEW for every view.
- deploy/seed/graph/registry.json: [{name, kind: view|mv, fqn, physical_fqn?, sql, depends_on:[fqn], refresh_cron}].
- `--break` drops stg_orders (kpi_revenue_by_region and kpi_exec_summary now fail); `--fix` recreates it.

## reset.py
Drops seeded schemas (CASCADE where supported, else per-object).

## Acceptance
- [ ] 8 tpch tables match tpch.tiny counts; rerun exits 0 and issues no DDL.
- [ ] orders_events$snapshots >= 3 rows; comments visible in system.metadata.table_comments.
- [ ] Every graph object selectable; registry.json depends_on complete.
- [ ] --break makes kpi_exec_summary fail; --fix restores.
Record live output in the report.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
