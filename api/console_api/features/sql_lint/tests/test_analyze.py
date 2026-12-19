"""sql_lint pure helpers: sqlglot warnings, write targets, CTAS body, EXPLAIN IO parsing."""

from __future__ import annotations

import json

from console_api.features.sql_lint.analyze import analyze, first_token_pos, parse_explain_io, strip_statement


def _msgs(sql: str, catalog: str | None = "iceberg", schema: str | None = "demo") -> list[str]:
    return [f.message for f in analyze(sql, catalog, schema).warnings]


def test_strip_statement_drops_trailing_semicolons_only():
    assert strip_statement("  SELECT 1 ;  \n") == "  SELECT 1"


def test_first_token_pos_is_one_based_and_skips_leading_blank_lines():
    assert first_token_pos("SELECT 1") == (1, 1)
    assert first_token_pos("\n  DROP TABLE x") == (2, 3)


def test_drop_and_truncate_are_flagged():
    assert any("DROP" in m for m in _msgs("DROP TABLE t"))
    assert any("TRUNCATE" in m for m in _msgs("TRUNCATE TABLE t"))


def test_delete_and_update_without_where_are_flagged_but_not_with_where():
    assert any("DELETE without WHERE" in m for m in _msgs("DELETE FROM iceberg.demo.t"))
    assert any("UPDATE without WHERE" in m for m in _msgs("UPDATE iceberg.demo.t SET a = 1"))
    assert _msgs("DELETE FROM iceberg.demo.t WHERE a = 1") == []
    assert _msgs("UPDATE iceberg.demo.t SET a = 1 WHERE b = 2") == []


def test_plain_select_has_no_warnings_and_no_write_target():
    res = analyze("SELECT 1", "iceberg", "demo")
    assert res.warnings == [] and res.write_target is None and res.body_sql is None


def test_write_to_other_catalog_than_session_is_flagged():
    msgs = _msgs("INSERT INTO memory.demo.t SELECT 1", catalog="iceberg")
    assert any("memory" in m and "iceberg" in m for m in msgs)
    assert _msgs("INSERT INTO iceberg.demo.t SELECT 1", catalog="iceberg") == []


def test_ctas_yields_target_and_select_body():
    res = analyze("CREATE TABLE iceberg.demo.out AS SELECT a FROM tpch.tiny.nation", "iceberg", "demo")
    assert res.write_target == "iceberg.demo.out"
    assert res.body_sql is not None and "nation" in res.body_sql and "CREATE" not in res.body_sql.upper()


def test_unqualified_write_target_uses_context_and_stays_unresolved_without_it():
    assert analyze("DELETE FROM t WHERE a=1", "iceberg", "demo").write_target == "iceberg.demo.t"
    assert analyze("DELETE FROM t WHERE a=1", None, None).write_target is None


def test_unparseable_sql_yields_no_findings():
    res = analyze("SELEC nonsense ((", "iceberg", "demo")
    assert res.root is None and res.warnings == []


def test_parse_explain_io_reads_writes_and_skips_incomplete_entries():
    plan = {
        "inputTableColumnInfos": [
            {"table": {"catalog": "tpch", "schemaTable": {"schema": "tiny", "table": "orders"}}},
            {"table": {"catalog": "tpch", "schemaTable": {"schema": "tiny", "table": "orders"}}},
            {"table": {"catalog": "tpch", "schemaTable": {"schema": "tiny"}}},
        ],
        "outputTable": {"catalog": "memory", "schemaTable": {"schema": "s", "table": "t"}},
    }
    reads, out = parse_explain_io(json.dumps(plan))
    assert reads == ["tpch.tiny.orders"]
    assert out == "memory.s.t"


def test_parse_explain_io_without_output_table():
    reads, out = parse_explain_io(json.dumps({"inputTableColumnInfos": []}))
    assert reads == [] and out is None
