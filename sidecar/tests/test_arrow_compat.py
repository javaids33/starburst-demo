"""fetch_arrow works across DuckDB API generations (fetch_arrow_table removed in 2.x) and for TrinoResult."""

import duckdb
import pyarrow as pa
import pytest

from starkey.engine.arrow_compat import fetch_arrow
from starkey.sources.starburst import TrinoResult


def test_duckdb_connection_result():
    con = duckdb.connect(":memory:")
    try:
        t = fetch_arrow(con.execute("SELECT 1 AS a, 'x' AS b"))
    finally:
        con.close()
    assert isinstance(t, pa.Table) and t.to_pydict() == {"a": [1], "b": ["x"]}


def test_duckdb_relation():
    con = duckdb.connect(":memory:")
    try:
        t = fetch_arrow(con.sql("SELECT * FROM range(3) r(i)"))
    finally:
        con.close()
    assert t.num_rows == 3


def test_legacy_only_method_and_reader():
    class Legacy:
        def fetch_arrow_table(self):
            return pa.table({"a": [1, 2]})

    class ReaderOnly:
        def arrow(self):
            return pa.table({"a": [5]}).to_reader()

    assert fetch_arrow(Legacy()).num_rows == 2
    assert fetch_arrow(ReaderOnly()).to_pydict() == {"a": [5]}


def test_trino_result_and_error():
    r = TrinoResult(columns=["n"], types=["bigint"], rows=[[7]])
    assert fetch_arrow(r).to_pydict() == {"n": [7]}
    with pytest.raises(TypeError):
        fetch_arrow(object())


def test_engine_create_table_from_arrow_and_execute_arrow():
    from starkey.engine.duckdb_engine import DuckDBEngine

    eng = DuckDBEngine()
    eng.startup()
    try:
        eng.create_table_from_arrow("t", pa.table({"n": [1, 2, 3]}))
        eng.create_table_from_arrow("t", pa.table({"n": [4, 5]}))  # replace
        assert eng.execute_arrow("SELECT sum(n) AS s FROM t").to_pydict() == {"s": [9]}
    finally:
        eng.shutdown()
