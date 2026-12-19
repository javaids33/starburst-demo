-- KPI views for dashboards. kpi_exec_summary reads stg_orders AND mart_customer_ltv (a diamond).
CREATE OR REPLACE VIEW iceberg.kpi.kpi_revenue_by_region AS
SELECT
  c.region_name,
  o.order_date,
  sum(o.total_price) AS revenue
FROM iceberg.stg.stg_orders o
JOIN iceberg.stg.stg_customers c ON c.customer_key = o.customer_key
GROUP BY c.region_name, o.order_date;
COMMENT ON VIEW iceberg.kpi.kpi_revenue_by_region IS 'Revenue by region and order date.';

CREATE OR REPLACE VIEW iceberg.kpi.kpi_top_customers AS
SELECT customer_key, customer_name, nation_name, lifetime_value, order_count
FROM iceberg.marts.mart_customer_ltv
ORDER BY lifetime_value DESC
LIMIT 20;
COMMENT ON VIEW iceberg.kpi.kpi_top_customers IS 'The 20 customers with the highest lifetime value.';

CREATE OR REPLACE VIEW iceberg.kpi.kpi_exec_summary AS
SELECT
  (SELECT sum(total_price) FROM iceberg.stg.stg_orders) AS total_revenue,
  (SELECT count(*) FROM iceberg.stg.stg_orders) AS order_count,
  (SELECT count(*) FROM iceberg.marts.mart_customer_ltv) AS customer_count,
  (SELECT max(lifetime_value) FROM iceberg.marts.mart_customer_ltv) AS top_customer_ltv;
COMMENT ON VIEW iceberg.kpi.kpi_exec_summary IS 'One-row executive summary: revenue, orders, customers and top customer value.';
