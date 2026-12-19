-- Staging views over the raw warehouse. Snake_case names, one row per source row.
CREATE OR REPLACE VIEW iceberg.stg.stg_orders AS
SELECT
  orderkey AS order_key,
  custkey AS customer_key,
  orderstatus AS order_status,
  orderpriority AS order_priority,
  totalprice AS total_price,
  orderdate AS order_date
FROM iceberg.tpch_raw.orders;
COMMENT ON VIEW iceberg.stg.stg_orders IS 'Staged orders: one row per order with snake_case column names.';

CREATE OR REPLACE VIEW iceberg.stg.stg_customers AS
SELECT
  c.custkey AS customer_key,
  c.name AS customer_name,
  c.mktsegment AS market_segment,
  c.acctbal AS account_balance,
  n.name AS nation_name,
  r.name AS region_name
FROM iceberg.tpch_raw.customer c
JOIN iceberg.tpch_raw.nation n ON c.nationkey = n.nationkey
JOIN iceberg.tpch_raw.region r ON n.regionkey = r.regionkey;
COMMENT ON VIEW iceberg.stg.stg_customers IS 'Staged customers with nation and region names resolved.';

CREATE OR REPLACE VIEW iceberg.stg.stg_lineitem AS
SELECT
  l.orderkey AS order_key,
  l.linenumber AS line_number,
  l.partkey AS part_key,
  l.suppkey AS supplier_key,
  l.quantity AS quantity,
  l.extendedprice AS extended_price,
  l.discount AS discount,
  l.extendedprice * (1 - l.discount) AS net_price,
  l.shipdate AS ship_date
FROM iceberg.tpch_raw.lineitem l;
COMMENT ON VIEW iceberg.stg.stg_lineitem IS 'Staged line items with net_price = extended_price * (1 - discount).';
