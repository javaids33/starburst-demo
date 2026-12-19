import pytest

from console_api.core.sqlsafe import (
    fqn,
    meta_table,
    parse_fqn,
    qualified,
    quote_ident,
    split_fqn,
    sql_literal,
    strip_meta_suffix,
    validate_ident,
)


def test_fqn():
    assert fqn("Iceberg", "Demo", "T") == "iceberg.demo.t"
    assert fqn("Iceberg", "Demo") == "iceberg.demo"
    assert fqn("c", "s", "T$snapshots", "Col") == "c.s.t.col"
    with pytest.raises(ValueError):
        fqn("c", "s", None, "x")


def test_strip_meta_suffix():
    assert strip_meta_suffix("t$snapshots") == ("t", "snapshots")
    assert strip_meta_suffix("t") == ("t", None)


def test_split_and_parse():
    assert split_fqn("Iceberg.Demo.T") == ("iceberg", "demo", "t")
    assert parse_fqn('a."b.c".d') == ["a", "b.c", "d"]
    assert parse_fqn('"a""b"') == ['a"b']
    for bad in ["", "a..b", "a.b.c.d.e", '"abc', 'a"b"']:
        with pytest.raises(ValueError):
            parse_fqn(bad)


@pytest.mark.parametrize("bad", ["a;b", 'a"b', "1a", "", "a b", "a-b", None])
def test_validate_ident_rejects(bad):
    with pytest.raises(ValueError):
        validate_ident(bad)


def test_ident_ok():
    assert validate_ident("a_1$x") == "a_1$x"
    assert quote_ident("abc") == '"abc"'
    assert qualified("c", "s", "t") == '"c"."s"."t"'


def test_meta_table():
    assert meta_table("c", "s", "t", "snapshots") == '"c"."s"."t$snapshots"'
    with pytest.raises(ValueError):
        meta_table("c", "s", "t", "evil; drop")


def test_sql_literal():
    assert sql_literal("o'brien") == "'o''brien'"
    assert sql_literal(None) == "NULL"
    assert sql_literal(True) == "TRUE"
    assert sql_literal(5) == "5"
    assert sql_literal(1.5) == "1.5"
