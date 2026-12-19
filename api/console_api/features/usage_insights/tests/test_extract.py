from __future__ import annotations

from console_api.features.usage_insights.extract import mine

ORD, CUS = "iceberg.finance_mart.orders", "iceberg.finance_mart.customer"
SQL = (
    "SELECT o.orderkey, c.name FROM iceberg.finance_mart.orders o "
    "JOIN iceberg.finance_mart.customer c ON o.custkey = c.custkey AND c.nation = 'FRANCE' "
    "WHERE o.orderdate >= DATE '2024-01-01' AND o.status IN ('F', 'O') AND o.totalprice > 100 GROUP BY 1, 2"
)


def test_joins_are_recorded_in_both_orientations():
    m = mine(SQL, "iceberg", "x")
    assert m.ok and m.tables == {ORD, CUS}
    assert (ORD, CUS, "custkey = custkey") in m.joins and (CUS, ORD, "custkey = custkey") in m.joins


def test_filters_mask_literals_and_strip_qualifiers():
    m = mine(SQL, "iceberg", "x")
    preds = {(f, col): p for f, col, p in m.filters}
    assert preds[(ORD, "status")] == "status IN (?)"
    assert preds[(ORD, "totalprice")] == "totalprice > ?"
    assert preds[(CUS, "nation")] == "nation = ?"  # single-table predicate inside the ON clause
    assert "FRANCE" not in " ".join(preds.values()) and "2024" not in " ".join(preds.values())


def test_masked_sql_hides_literals_but_keeps_ordinals():
    m = mine(SQL, "iceberg", "x")
    assert "FRANCE" not in m.masked_sql and "2024-01-01" not in m.masked_sql and "100" not in m.masked_sql
    assert "GROUP BY 1, 2" in m.masked_sql


def test_fingerprint_ignores_literals():
    a = mine("SELECT a FROM iceberg.s.t WHERE b = 1", None, None)
    b = mine("SELECT a FROM iceberg.s.t WHERE b = 99", None, None)
    c = mine("SELECT a FROM iceberg.s.t WHERE c = 1", None, None)
    assert a.fingerprint == b.fingerprint != c.fingerprint


def test_unqualified_columns_resolve_with_one_table_and_defaults():
    m = mine("select status, region from orders where status = 'F'", "iceberg", "sales")
    assert ("iceberg.sales.orders", "status") in m.columns
    assert ("iceberg.sales.orders", "status", "status = ?") in m.filters


def test_ambiguous_unqualified_column_is_skipped_with_two_tables():
    m = mine("select status from iceberg.s.a join iceberg.s.b on a.id = b.id where status = 1", None, None)
    assert not m.filters and ("iceberg.s.a", "status") not in m.columns


def test_cte_names_are_not_tables_and_using_joins_work():
    m = mine("WITH x AS (SELECT 1 AS id) SELECT * FROM x JOIN iceberg.s.t ON x.id = t.id", "iceberg", "s")
    assert m.tables == {"iceberg.s.t"}
    u = mine("SELECT * FROM iceberg.s.a JOIN iceberg.s.b USING (id)", None, None)
    assert ("iceberg.s.a", "iceberg.s.b", "id = id") in u.joins


def test_comma_join_equality_in_where_counts_as_join():
    m = mine("SELECT 1 FROM iceberg.s.a a, iceberg.s.b b WHERE a.k = b.fk AND a.x = 3", None, None)
    assert ("iceberg.s.a", "iceberg.s.b", "k = fk") in m.joins
    assert ("iceberg.s.a", "x", "x = ?") in m.filters


def test_unparseable_or_empty_sql_is_not_ok():
    assert not mine("select from where ((", "a", "b").ok
    assert not mine("", "a", "b").ok and not mine(None).ok
