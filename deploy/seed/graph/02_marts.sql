-- Marts in the managed-MV layout: a physical <name>__v1 table plus a view <name> over it.
-- The managed MV adopts these objects without renames. Each -- refresh directive is the cron for that mart.
-- refresh: 0 2 * * *
CREATE TABLE iceberg.marts.mart_daily_revenue__v1 AS
SELECT
  o.order_date,
  count(DISTINCT o.order_key) AS order_count,
  sum(l.net_price) AS revenue
FROM iceberg.stg.stg_orders o
JOIN iceberg.stg.stg_lineitem l ON l.order_key = o.order_key
GROUP BY o.order_date;
CREATE OR REPLACE VIEW iceberg.marts.mart_daily_revenue AS SELECT * FROM iceberg.marts.mart_daily_revenue__v1;
COMMENT ON VIEW iceberg.marts.mart_daily_revenue IS 'Revenue and distinct order count per order date.';

-- refresh: 0 2 * * *
CREATE TABLE iceberg.marts.mart_customer_ltv__v1 AS
SELECT
  c.customer_key,
  c.customer_name,
  c.nation_name,
  c.region_name,
  count(*) AS order_count,
  sum(o.total_price) AS lifetime_value
FROM iceberg.stg.stg_orders o
JOIN iceberg.stg.stg_customers c ON c.customer_key = o.customer_key
GROUP BY c.customer_key, c.customer_name, c.nation_name, c.region_name;
CREATE OR REPLACE VIEW iceberg.marts.mart_customer_ltv AS SELECT * FROM iceberg.marts.mart_customer_ltv__v1;
COMMENT ON VIEW iceberg.marts.mart_customer_ltv IS 'Lifetime order value and order count per customer.';

-- refresh: 15 2 * * *
CREATE TABLE iceberg.marts.mart_supplier_perf__v1 AS
SELECT
  supplier_key,
  count(*) AS line_count,
  sum(net_price) AS net_revenue,
  avg(quantity) AS avg_quantity
FROM iceberg.stg.stg_lineitem
GROUP BY supplier_key;
CREATE OR REPLACE VIEW iceberg.marts.mart_supplier_perf AS SELECT * FROM iceberg.marts.mart_supplier_perf__v1;
COMMENT ON VIEW iceberg.marts.mart_supplier_perf IS 'Line count and net revenue per supplier.';

-- A deliberately heavy mart for slow-query demos: a self cross join capped by LIMIT.
-- refresh: 0 4 * * 0
CREATE TABLE iceberg.marts.mart_slow__v1 AS
SELECT
  a.order_key AS left_order_key,
  b.order_key AS right_order_key,
  a.net_price * b.net_price AS pair_value
FROM iceberg.stg.stg_lineitem a
CROSS JOIN iceberg.stg.stg_lineitem b
LIMIT 1000000;
CREATE OR REPLACE VIEW iceberg.marts.mart_slow AS SELECT * FROM iceberg.marts.mart_slow__v1;
COMMENT ON VIEW iceberg.marts.mart_slow IS 'Heavy self cross join of line items, capped at one million rows. Slow on purpose.';
