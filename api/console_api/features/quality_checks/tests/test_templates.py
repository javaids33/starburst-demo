from __future__ import annotations

from decimal import Decimal

import pytest

from console_api.features.quality_checks import templates as t


def test_canonical_fqn() -> None:
    assert t.canonical_fqn("Iceberg.Demo.T") == "iceberg.demo.t"
    for bad in ("demo.t", "a.b.c.d", 'a."b c".d', "a.b.c;drop"):
        with pytest.raises(t.CheckSpecError):
            t.canonical_fqn(bad)


def test_compile_templates() -> None:
    f = "iceberg.demo.t"
    assert t.compile_check("row_count_min", f, {"min": 1}) == 'SELECT count(*) FROM "iceberg"."demo"."t"'
    assert "100.0 * count_if(\"c\" IS NULL)" in t.compile_check("null_pct_max", f, {"column": "c", "max_pct": 5})
    assert t.compile_check("unique", f, {"column": "id"}) == (
        'SELECT count(*) - count(DISTINCT "id") FROM "iceberg"."demo"."t"')
    sql = t.compile_check("range", f, {"column": "x", "min": 0, "max": 10, "sample_pct": 10})
    assert 'count_if("x" < 0 OR "x" > 10)' in sql and "TABLESAMPLE BERNOULLI(10)" in sql


@pytest.mark.parametrize("kind,params", [
    ("row_count_min", {}), ("row_count_between", {"min": 5, "max": 1}), ("null_pct_max", {"max_pct": 1}),
    ("null_pct_max", {"column": "a b", "max_pct": 1}), ("unique", {}), ("range", {"column": "x"}),
    ("unique", {"column": "x", "sample_pct": 0}), ("scalar_threshold", {"op": "zz", "value": 1}),
    ("nope", {}),
])
def test_compile_rejects(kind: str, params: dict) -> None:
    with pytest.raises(t.CheckSpecError):
        t.compile_check(kind, "iceberg.demo.t", params, "SELECT 1")


def test_raw_sql_validation() -> None:
    assert t.compile_check("custom_sql", "a.b.c", {}, "SELECT 1;") == "SELECT 1"
    for bad in ("DROP TABLE a.b.c", "SELECT 1; SELECT 2", "", None, "INSERT INTO a.b.c VALUES (1)"):
        with pytest.raises(t.CheckSpecError):
            t.compile_check("custom_sql", "a.b.c", {}, bad)


def test_evaluate_templates() -> None:
    ev = t.evaluate
    assert ev("row_count_min", {"min": 1}, [[5]])[0] == "pass"
    assert ev("row_count_min", {"min": 1e6}, [[5]])[0] == "fail"
    assert ev("row_count_between", {"min": 1, "max": 10}, [[11]])[0] == "fail"
    assert ev("non_empty", {}, [[0]])[0] == "fail"
    assert ev("null_pct_max", {"max_pct": 5}, [["4.5"]])[:2] == ("pass", Decimal("4.5"))
    assert ev("unique", {}, [[2]])[0] == "fail"
    assert ev("range", {}, [[0]])[0] == "pass"
    assert ev("scalar_threshold", {"op": "lt", "value": 10}, [[3]])[0] == "pass"
    assert ev("scalar_threshold", {"op": "gte", "value": 10}, [[3]])[0] == "fail"
    assert ev("unique", {}, [])[0] == "error"
    assert ev("unique", {}, [["x"]])[0] == "error"


def test_evaluate_custom_sql() -> None:
    ev = t.evaluate
    assert ev("custom_sql", {}, [])[0] == "pass"
    assert ev("custom_sql", {}, [[True]])[0] == "pass"
    assert ev("custom_sql", {}, [[0]])[0] == "pass"
    assert ev("custom_sql", {}, [[False]])[0] == "fail"
    assert ev("custom_sql", {}, [[3]])[0] == "fail"
    assert ev("custom_sql", {}, [[None]])[0] == "fail"
