import pytest

from starkey_api.core.sqlnorm import fingerprint, normalize_sql, plan_hash


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("SELECT 1", "select ?"),
        ("select * from T where id = 42;", "select * from t where id = ?"),
        ("SELECT a FROM t -- trailing comment\nWHERE b = 'x'", "select a from t where b = ?"),
        ("SELECT /* hint */ a FROM t", "select a from t"),
        ("select 'it''s' as s", "select ? as s"),
        ('SELECT "MixedCase" FROM "My Table"', 'select "MixedCase" from "My Table"'),
        ("select a from t where x in (1, 2, 3)", "select a from t where x in (?)"),
        ("select a from t where x IN ('a','b')", "select a from t where x in (?)"),
        ("select  a\n\tfrom   t ;;", "select a from t"),
        ("select t2.col1 from t2 where col1 > 3.5e2", "select t2.col1 from t2 where col1 > ?"),
        ("select x from t where d = date '2024-01-01'", "select x from t where d = date ?"),
        ("select .5 + 7", "select ? + ?"),
        ("", ""),
        (None, ""),
    ],
)
def test_normalize(raw, expected):
    assert normalize_sql(raw) == expected


def test_fingerprint_stable_across_literals_and_case():
    a = fingerprint("SELECT * FROM t WHERE id = 1 AND n IN (1,2)")
    b = fingerprint("select *  from T where id = 99 and n in (5, 6, 7) -- c\n;")
    assert a == b and len(a) == 16
    assert fingerprint("select * from u") != a


def test_comment_inside_string_is_literal():
    assert normalize_sql("select '-- not a comment' from t") == "select ? from t"


def test_plan_hash_ignores_ids_and_stats():
    p1 = '{"0": {"id": "8", "name": "Output", "children": [{"id": "5", "name": "TableScan", "children": []}]}}'
    p2 = (
        '{"0": {"id": "99", "name": "Output", "estimates": [1], '
        '"children": [{"id": "1", "name": "TableScan", "children": []}]}}'
    )
    p3 = '{"0": {"id": "8", "name": "Output", "children": [{"id": "5", "name": "Filter", "children": []}]}}'
    assert plan_hash(p1) == plan_hash(p2) != plan_hash(p3)
    assert plan_hash(None) is None and plan_hash("not json") is None and plan_hash("{}") is None
