"""sql_lint service and HTTP API unit tests (FakeTrino scripts EXPLAIN plans; no live Trino)."""

from __future__ import annotations

import json
import time

from starkey_api.core.trino import TrinoError
from starkey_api.features.sql_lint.router import CheckIn
from starkey_api.features.sql_lint.service import SqlLintService
from starkey_api.testing import FakeTrino, app_client, make_ctx

ORDERS_IO = {
    "inputTableColumnInfos": [{"table": {"catalog": "tpch", "schemaTable": {"schema": "tiny", "table": "orders"}}}]
}
NATION_IO = {
    "inputTableColumnInfos": [{"table": {"catalog": "tpch", "schemaTable": {"schema": "tiny", "table": "nation"}}}]
}


def _fake() -> FakeTrino:
    t = FakeTrino()
    # Trino counts line 1 columns from the 24-char EXPLAIN prefix: column 39 is column 15 of the statement
    t.when(
        r"VALIDATE.*tiny\.nope",
        error=TrinoError("Table 'tpch.tiny.nope' does not exist", "TABLE_NOT_FOUND", "USER_ERROR", line=1, column=39),
    )
    t.when(r"TYPE IO.*tiny\.orders", columns=[("Query Plan", "varchar")], rows=[[json.dumps(ORDERS_IO)]])
    t.when(r"TYPE IO.*tiny\.nation", columns=[("Query Plan", "varchar")], rows=[[json.dumps(NATION_IO)]])
    return t


def _svc(trino: FakeTrino | None = None) -> SqlLintService:
    ctx = make_ctx(trino=trino or _fake())
    return SqlLintService(ctx)


async def test_misspelled_table_is_an_error_diagnostic_with_position():
    out = await _svc().check(["SELECT * FROM tpch.tiny.nope"], catalog="tpch", schema="tiny")
    assert out["diagnostics"] == [
        {
            "idx": 0,
            "severity": "error",
            "message": "Table 'tpch.tiny.nope' does not exist",
            "line": 1,
            "col": 15,
        }
    ]
    assert out["io"] == [{"idx": 0, "reads": [], "writes": None}]


async def test_ctas_reports_reads_and_write_target():
    trino = _fake()
    trino.when(r"TYPE IO.*nation", columns=[("Query Plan", "varchar")], rows=[[json.dumps(NATION_IO)]])
    out = await _svc(trino).check(
        ["CREATE TABLE iceberg.demo.out AS SELECT * FROM tpch.tiny.nation"], catalog="iceberg", schema="demo"
    )
    assert out["diagnostics"] == []
    assert out["io"] == [{"idx": 0, "reads": ["tpch.tiny.nation"], "writes": "iceberg.demo.out"}]
    # the dry run inspects the SELECT body only, so the target table is never created
    io_calls = [c["sql"] for c in trino.calls if "TYPE IO" in c["sql"]]
    assert io_calls and all("CREATE" not in s.upper() for s in io_calls)


async def test_explain_io_output_table_wins_over_sqlglot_target():
    plan = {**ORDERS_IO, "outputTable": {"catalog": "memory", "schemaTable": {"schema": "s", "table": "t"}}}
    trino = FakeTrino().when(r"TYPE IO", columns=[("Query Plan", "varchar")], rows=[[json.dumps(plan)]])
    out = await _svc(trino).check(["INSERT INTO memory.s.t SELECT * FROM tpch.tiny.orders"])
    assert out["io"][0] == {"idx": 0, "reads": ["tpch.tiny.orders"], "writes": "memory.s.t"}


async def test_drop_and_delete_without_where_are_warnings_on_their_statements():
    out = await _svc().check(
        ["DROP TABLE iceberg.demo.a", "SELECT 1", "DELETE FROM iceberg.demo.b"], catalog="iceberg", schema="demo"
    )
    sev = [(d["idx"], d["severity"]) for d in out["diagnostics"]]
    assert sev == [(0, "warning"), (2, "warning")]
    assert out["io"][2]["writes"] == "iceberg.demo.b"


async def test_blank_statements_are_skipped_and_idx_keeps_batch_position():
    out = await _svc().check(["  ", "SELECT * FROM tpch.tiny.nope", ";"])
    assert [d["idx"] for d in out["diagnostics"]] == [1]
    assert [e["idx"] for e in out["io"]] == [1]


async def test_trailing_semicolon_is_not_sent_to_explain():
    trino = _fake()
    await _svc(trino).check(["SELECT 1;"])
    assert all(";" not in c["sql"].split("(TYPE")[0] and not c["sql"].rstrip().endswith(";") for c in trino.calls)


async def test_io_convenience_returns_reads_and_writes():
    res = await _svc().io("SELECT * FROM tpch.tiny.orders")
    assert res == {"reads": ["tpch.tiny.orders"], "writes": None}


async def test_user_and_source_are_passed_to_trino():
    trino = _fake()
    await _svc(trino).check(["SELECT 1"], user="alice")
    assert {c["user"] for c in trino.calls} == {"alice"}
    assert {c["source"] for c in trino.calls} == {"starkey-sql_lint"}
    assert "feature:sql_lint" in trino.calls[0]["tags"]


async def test_ten_statements_run_concurrently_and_quickly():
    trino = _fake()
    started = time.perf_counter()
    out = await _svc(trino).check([f"SELECT {i} FROM tpch.tiny.orders" for i in range(10)])
    assert time.perf_counter() - started < 5
    assert len(out["io"]) == 10 and out["diagnostics"] == []


def test_checkin_accepts_schema_alias_and_rejects_empty_list():
    body = CheckIn.model_validate({"statements": ["SELECT 1"], "catalog": "iceberg", "schema": "demo"})
    assert body.schema_name == "demo"
    try:
        CheckIn.model_validate({"statements": []})
    except ValueError:
        return
    raise AssertionError("empty statements should be rejected")


async def test_http_check_endpoint_returns_diagnostics_and_io():
    trino = _fake()
    async with app_client(["sql_lint"], trino=trino, user="alice") as client:
        r = await client.post(
            "/api/v1/sql_lint/check",
            json={
                "statements": ["SELECT * FROM tpch.tiny.nope", "SELECT * FROM tpch.tiny.orders"],
                "catalog": "tpch",
                "schema": "tiny",
            },
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["diagnostics"][0]["severity"] == "error"
        assert body["io"][1]["reads"] == ["tpch.tiny.orders"]
        assert {c["user"] for c in trino.calls} == {"alice"}


async def test_line_one_error_column_excludes_explain_prefix():
    trino = FakeTrino().when(r"VALIDATE", error=TrinoError("bad", "SYNTAX_ERROR", "USER_ERROR", line=1, column=39))
    out = await _svc(trino).check(["SELECT * FROM tpch.tiny.nope"])
    assert out["diagnostics"][0]["col"] == 15
