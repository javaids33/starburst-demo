from console_api.features.lineage.viewparse import parse_view

C, S = "iceberg", "demo"


def cols(r):
    return set(r.columns)


def test_cte():
    r = parse_view("WITH a AS (SELECT id, sum(x) AS s FROM t GROUP BY id) SELECT id, s AS total FROM a", C, S)
    assert r.tables == ["iceberg.demo.t"]
    assert cols(r) == {
        ("iceberg.demo.t", "id", "id", "passthrough"),
        ("iceberg.demo.t", "x", "total", "aggregate"),
    }


def test_join_qualified_and_cross_schema():
    r = parse_view(
        "SELECT o.id, c.name AS customer, o.amt + 1 AS amt1 FROM orders o JOIN lake.crm.customers c ON c.id = o.cid",
        C, S,
    )
    assert set(r.tables) == {"iceberg.demo.orders", "lake.crm.customers"}
    assert cols(r) == {
        ("iceberg.demo.orders", "id", "id", "passthrough"),
        ("lake.crm.customers", "name", "customer", "passthrough"),
        ("iceberg.demo.orders", "amt", "amt1", "derived"),
    }


def test_alias_and_cast():
    r = parse_view('SELECT CAST(a AS bigint) AS a_big, b AS "renamed" FROM "T"', "Iceberg", "Demo")
    assert cols(r) == {
        ("iceberg.demo.t", "a", "a_big", "cast"),
        ("iceberg.demo.t", "b", "renamed", "passthrough"),
    }


def test_aggregate():
    r = parse_view("SELECT region, count(*) AS n, max(amount) AS top FROM sales GROUP BY region", C, S)
    assert ("iceberg.demo.sales", "region", "region", "passthrough") in cols(r)
    assert ("iceberg.demo.sales", "amount", "top", "aggregate") in cols(r)


def test_nested_views_and_subqueries():
    r = parse_view(
        "SELECT q.k, upper(q.v) AS v FROM (SELECT id AS k, name AS v FROM (SELECT * FROM base) b) q "
        "WHERE q.k IN (SELECT id FROM other)",
        C, S, view_columns=["k", "v"],
    )
    assert set(r.tables) == {"iceberg.demo.base", "iceberg.demo.other"}
    assert ("iceberg.demo.base", "id", "k", "passthrough") in cols(r)
    assert ("iceberg.demo.base", "name", "v", "derived") in cols(r)


def test_star_expansion_and_union():
    r = parse_view("SELECT * FROM t", C, S, view_columns=["id", "name"])
    assert cols(r) == {("iceberg.demo.t", "id", "id", "passthrough"), ("iceberg.demo.t", "name", "name", "passthrough")}
    u = parse_view("SELECT id FROM t UNION ALL SELECT id FROM u", C, S)
    assert cols(u) == {("iceberg.demo.t", "id", "id", "passthrough"), ("iceberg.demo.u", "id", "id", "passthrough")}


def test_cte_name_is_not_a_table():
    r = parse_view("WITH x AS (SELECT 1 AS a FROM t) SELECT a FROM x", C, S)
    assert r.tables == ["iceberg.demo.t"]


def test_ctas_sql_transforms_classify_aggregates_and_functions():
    from console_api.features.lineage.ingest import merge_transform, sql_transforms

    t = "iceberg.s.src"
    row = {
        "sql": f"CREATE TABLE iceberg.s.agg AS SELECT count(email) AS n, upper(email) AS u, email AS e, "
               f"max(email) AS m FROM {t}",
        "catalog": "iceberg", "schema_name": "s",
    }
    tr = sql_transforms(row, ["n", "u", "e", "m"])
    assert merge_transform("passthrough", tr[(t, "email", "n")]) == "aggregate"
    assert merge_transform("passthrough", tr[(t, "email", "m")]) == "aggregate"
    assert merge_transform("passthrough", tr[(t, "email", "u")]) == "derived"
    assert merge_transform("passthrough", tr[(t, "email", "e")]) == "passthrough"
    assert merge_transform("derived", None) == "derived"
    assert sql_transforms({"sql": "not sql ((("}, []) == {}
    assert sql_transforms({"sql": "DROP TABLE x"}, []) == {}
