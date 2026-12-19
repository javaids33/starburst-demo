-- nl2sql_eval: evaluation cases (seeded from cases.py), runs and per-case results.
CREATE TABLE IF NOT EXISTS nl2sql_eval_cases (
    id          text        PRIMARY KEY,
    question    text        NOT NULL,
    gold_sql    text        NOT NULL,
    catalog     text        NOT NULL DEFAULT 'tpch',
    schema      text        NOT NULL DEFAULT 'tiny',
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS nl2sql_eval_runs (
    id              text             PRIMARY KEY,
    provider        text,
    model           text,
    run_as          text             NOT NULL,
    state           text             NOT NULL DEFAULT 'running',
    total           int              NOT NULL DEFAULT 0,
    started_at      timestamptz      NOT NULL DEFAULT now(),
    finished_at     timestamptz,
    accuracy        double precision,
    validated_rate  double precision,
    avg_latency_ms  double precision,
    error           text
);
CREATE INDEX IF NOT EXISTS nl2sql_eval_runs_started_idx ON nl2sql_eval_runs (started_at DESC);

CREATE TABLE IF NOT EXISTS nl2sql_eval_results (
    run_id          text     NOT NULL REFERENCES nl2sql_eval_runs (id) ON DELETE CASCADE,
    case_id         text     NOT NULL REFERENCES nl2sql_eval_cases (id),
    generated_sql   text,
    validated       boolean  NOT NULL DEFAULT false,
    match           boolean  NOT NULL DEFAULT false,
    error           text,
    latency_ms      int,
    PRIMARY KEY (run_id, case_id)
);

INSERT INTO nl2sql_eval_cases (id, question, gold_sql, catalog, schema) VALUES
    ('tpch-01', $q$How many customers are there?$q$, $q$SELECT count(*) AS customer_count FROM tpch.tiny.customer$q$, 'tpch', 'tiny'),
    ('tpch-02', $q$How many orders were placed in total?$q$, $q$SELECT count(*) AS order_count FROM tpch.tiny.orders$q$, 'tpch', 'tiny'),
    ('tpch-03', $q$How many nations are there?$q$, $q$SELECT count(*) AS nation_count FROM tpch.tiny.nation$q$, 'tpch', 'tiny'),
    ('tpch-04', $q$How many regions are there?$q$, $q$SELECT count(*) AS region_count FROM tpch.tiny.region$q$, 'tpch', 'tiny'),
    ('tpch-05', $q$List the names of all regions.$q$, $q$SELECT name FROM tpch.tiny.region$q$, 'tpch', 'tiny'),
    ('tpch-06', $q$What is the total number of line items?$q$, $q$SELECT count(*) AS lineitem_count FROM tpch.tiny.lineitem$q$, 'tpch', 'tiny'),
    ('tpch-07', $q$What is the total account balance across all customers?$q$, $q$SELECT sum(acctbal) AS total_balance FROM tpch.tiny.customer$q$, 'tpch', 'tiny'),
    ('tpch-08', $q$What is the average retail price of parts?$q$, $q$SELECT avg(retailprice) AS avg_price FROM tpch.tiny.part$q$, 'tpch', 'tiny'),
    ('tpch-09', $q$How many suppliers are in each nation? Show the nation name and the count.$q$, $q$SELECT n.name, count(*) AS supplier_count FROM tpch.tiny.supplier s JOIN tpch.tiny.nation n ON s.nationkey = n.nationkey GROUP BY n.name$q$, 'tpch', 'tiny'),
    ('tpch-10', $q$How many customers are in each market segment?$q$, $q$SELECT mktsegment, count(*) AS customers FROM tpch.tiny.customer GROUP BY mktsegment$q$, 'tpch', 'tiny'),
    ('tpch-11', $q$What are the distinct order statuses?$q$, $q$SELECT DISTINCT orderstatus FROM tpch.tiny.orders$q$, 'tpch', 'tiny'),
    ('tpch-12', $q$Which nations are in the AMERICA region?$q$, $q$SELECT n.name FROM tpch.tiny.nation n JOIN tpch.tiny.region r ON n.regionkey = r.regionkey WHERE r.name = 'AMERICA'$q$, 'tpch', 'tiny'),
    ('tpch-13', $q$How many orders were placed in 1995?$q$, $q$SELECT count(*) AS order_count FROM tpch.tiny.orders WHERE orderdate >= DATE '1995-01-01' AND orderdate < DATE '1996-01-01'$q$, 'tpch', 'tiny'),
    ('tpch-14', $q$What is the total revenue from line items, extended price after discount?$q$, $q$SELECT sum(extendedprice * (1 - discount)) AS revenue FROM tpch.tiny.lineitem$q$, 'tpch', 'tiny'),
    ('tpch-15', $q$How many line items were shipped by AIR?$q$, $q$SELECT count(*) AS n FROM tpch.tiny.lineitem WHERE shipmode = 'AIR'$q$, 'tpch', 'tiny'),
    ('tpch-16', $q$Which customers have an account balance above 9000?$q$, $q$SELECT name FROM tpch.tiny.customer WHERE acctbal > 9000$q$, 'tpch', 'tiny'),
    ('tpch-17', $q$How many parts are there per container?$q$, $q$SELECT container, count(*) AS part_count FROM tpch.tiny.part GROUP BY container$q$, 'tpch', 'tiny'),
    ('tpch-18', $q$What is the total quantity ordered for each return flag?$q$, $q$SELECT returnflag, sum(quantity) AS total_qty FROM tpch.tiny.lineitem GROUP BY returnflag$q$, 'tpch', 'tiny'),
    ('tpch-19', $q$Which orders have a total price above 400000?$q$, $q$SELECT orderkey FROM tpch.tiny.orders WHERE totalprice > 400000$q$, 'tpch', 'tiny'),
    ('tpch-20', $q$How many distinct customers have placed orders?$q$, $q$SELECT count(DISTINCT custkey) AS customers FROM tpch.tiny.orders$q$, 'tpch', 'tiny'),
    ('tpch-21', $q$How many orders are there per order priority?$q$, $q$SELECT orderpriority, count(*) AS n FROM tpch.tiny.orders GROUP BY orderpriority$q$, 'tpch', 'tiny'),
    ('tpch-22', $q$Which suppliers are located in GERMANY?$q$, $q$SELECT s.name FROM tpch.tiny.supplier s JOIN tpch.tiny.nation n ON s.nationkey = n.nationkey WHERE n.name = 'GERMANY'$q$, 'tpch', 'tiny'),
    ('tpch-23', $q$What is the average order total price for each order status?$q$, $q$SELECT orderstatus, avg(totalprice) AS avg_total FROM tpch.tiny.orders GROUP BY orderstatus$q$, 'tpch', 'tiny'),
    ('tpch-24', $q$How many customers placed more than 30 orders?$q$, $q$SELECT count(*) AS customers FROM (SELECT custkey FROM tpch.tiny.orders GROUP BY custkey HAVING count(*) > 30) t$q$, 'tpch', 'tiny'),
    ('tpch-25', $q$What is the maximum supply cost in partsupp?$q$, $q$SELECT max(supplycost) AS max_cost FROM tpch.tiny.partsupp$q$, 'tpch', 'tiny'),
    ('tpch-26', $q$Which line items have a discount of at least 0.10 and a quantity above 45?$q$, $q$SELECT orderkey, linenumber FROM tpch.tiny.lineitem WHERE discount >= 0.10 AND quantity > 45$q$, 'tpch', 'tiny'),
    ('tpch-27', $q$What is the total extended price of line items per ship year?$q$, $q$SELECT year(shipdate) AS ship_year, sum(extendedprice) AS total FROM tpch.tiny.lineitem GROUP BY year(shipdate)$q$, 'tpch', 'tiny'),
    ('tpch-28', $q$How many parts are made by Manufacturer#1?$q$, $q$SELECT count(*) AS n FROM tpch.tiny.part WHERE mfgr = 'Manufacturer#1'$q$, 'tpch', 'tiny'),
    ('tpch-29', $q$Which customers are in the BUILDING segment and live in FRANCE?$q$, $q$SELECT c.name FROM tpch.tiny.customer c JOIN tpch.tiny.nation n ON c.nationkey = n.nationkey WHERE c.mktsegment = 'BUILDING' AND n.name = 'FRANCE'$q$, 'tpch', 'tiny'),
    ('tpch-30', $q$How many distinct ship modes are used?$q$, $q$SELECT count(DISTINCT shipmode) AS modes FROM tpch.tiny.lineitem$q$, 'tpch', 'tiny')
ON CONFLICT (id) DO NOTHING;
