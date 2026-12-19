"""Seed cases for nl2sql_eval: 30 questions on the tpch catalog (schema tiny).

Each gold query is read-only, fully qualified and deterministic in its result set. The migration
(migrations/001_eval.sql) seeds these rows; `scripts` regenerate it with `python cases.py > migrations/...`.
"""

from __future__ import annotations

CATALOG = "tpch"
SCHEMA = "tiny"

CASES: list[tuple[str, str]] = [
    ("How many customers are there?",
     "SELECT count(*) AS customer_count FROM tpch.tiny.customer"),
    ("How many orders were placed in total?",
     "SELECT count(*) AS order_count FROM tpch.tiny.orders"),
    ("How many nations are there?",
     "SELECT count(*) AS nation_count FROM tpch.tiny.nation"),
    ("How many regions are there?",
     "SELECT count(*) AS region_count FROM tpch.tiny.region"),
    ("List the names of all regions.",
     "SELECT name FROM tpch.tiny.region"),
    ("What is the total number of line items?",
     "SELECT count(*) AS lineitem_count FROM tpch.tiny.lineitem"),
    ("What is the total account balance across all customers?",
     "SELECT sum(acctbal) AS total_balance FROM tpch.tiny.customer"),
    ("What is the average retail price of parts?",
     "SELECT avg(retailprice) AS avg_price FROM tpch.tiny.part"),
    ("How many suppliers are in each nation? Show the nation name and the count.",
     "SELECT n.name, count(*) AS supplier_count FROM tpch.tiny.supplier s "
     "JOIN tpch.tiny.nation n ON s.nationkey = n.nationkey GROUP BY n.name"),
    ("How many customers are in each market segment?",
     "SELECT mktsegment, count(*) AS customers FROM tpch.tiny.customer GROUP BY mktsegment"),
    ("What are the distinct order statuses?",
     "SELECT DISTINCT orderstatus FROM tpch.tiny.orders"),
    ("Which nations are in the AMERICA region?",
     "SELECT n.name FROM tpch.tiny.nation n JOIN tpch.tiny.region r "
     "ON n.regionkey = r.regionkey WHERE r.name = 'AMERICA'"),
    ("How many orders were placed in 1995?",
     "SELECT count(*) AS order_count FROM tpch.tiny.orders "
     "WHERE orderdate >= DATE '1995-01-01' AND orderdate < DATE '1996-01-01'"),
    ("What is the total revenue from line items, extended price after discount?",
     "SELECT sum(extendedprice * (1 - discount)) AS revenue FROM tpch.tiny.lineitem"),
    ("How many line items were shipped by AIR?",
     "SELECT count(*) AS n FROM tpch.tiny.lineitem WHERE shipmode = 'AIR'"),
    ("Which customers have an account balance above 9000?",
     "SELECT name FROM tpch.tiny.customer WHERE acctbal > 9000"),
    ("How many parts are there per container?",
     "SELECT container, count(*) AS part_count FROM tpch.tiny.part GROUP BY container"),
    ("What is the total quantity ordered for each return flag?",
     "SELECT returnflag, sum(quantity) AS total_qty FROM tpch.tiny.lineitem GROUP BY returnflag"),
    ("Which orders have a total price above 400000?",
     "SELECT orderkey FROM tpch.tiny.orders WHERE totalprice > 400000"),
    ("How many distinct customers have placed orders?",
     "SELECT count(DISTINCT custkey) AS customers FROM tpch.tiny.orders"),
    ("How many orders are there per order priority?",
     "SELECT orderpriority, count(*) AS n FROM tpch.tiny.orders GROUP BY orderpriority"),
    ("Which suppliers are located in GERMANY?",
     "SELECT s.name FROM tpch.tiny.supplier s JOIN tpch.tiny.nation n "
     "ON s.nationkey = n.nationkey WHERE n.name = 'GERMANY'"),
    ("What is the average order total price for each order status?",
     "SELECT orderstatus, avg(totalprice) AS avg_total FROM tpch.tiny.orders GROUP BY orderstatus"),
    ("How many customers placed more than 30 orders?",
     "SELECT count(*) AS customers FROM (SELECT custkey FROM tpch.tiny.orders "
     "GROUP BY custkey HAVING count(*) > 30) t"),
    ("What is the maximum supply cost in partsupp?",
     "SELECT max(supplycost) AS max_cost FROM tpch.tiny.partsupp"),
    ("Which line items have a discount of at least 0.10 and a quantity above 45?",
     "SELECT orderkey, linenumber FROM tpch.tiny.lineitem WHERE discount >= 0.10 AND quantity > 45"),
    ("What is the total extended price of line items per ship year?",
     "SELECT year(shipdate) AS ship_year, sum(extendedprice) AS total FROM tpch.tiny.lineitem "
     "GROUP BY year(shipdate)"),
    ("How many parts are made by Manufacturer#1?",
     "SELECT count(*) AS n FROM tpch.tiny.part WHERE mfgr = 'Manufacturer#1'"),
    ("Which customers are in the BUILDING segment and live in FRANCE?",
     "SELECT c.name FROM tpch.tiny.customer c JOIN tpch.tiny.nation n ON c.nationkey = n.nationkey "
     "WHERE c.mktsegment = 'BUILDING' AND n.name = 'FRANCE'"),
    ("How many distinct ship modes are used?",
     "SELECT count(DISTINCT shipmode) AS modes FROM tpch.tiny.lineitem"),
]


def _quote(s: str) -> str:
    return "$q$" + s + "$q$"


def seed_sql() -> str:
    rows = []
    for i, (question, gold) in enumerate(CASES, start=1):
        rows.append(
            f"    ('tpch-{i:02d}', {_quote(question)}, {_quote(gold)}, '{CATALOG}', '{SCHEMA}')"
        )
    return (
        "INSERT INTO nl2sql_eval_cases (id, question, gold_sql, catalog, schema) VALUES\n"
        + ",\n".join(rows)
        + "\nON CONFLICT (id) DO NOTHING;\n"
    )


if __name__ == "__main__":
    print(seed_sql(), end="")
