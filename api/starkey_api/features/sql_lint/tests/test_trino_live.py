"""sql_lint against the live Trino (EXPLAIN only: nothing is scanned or written).

Skipped when Trino is not reachable at STARKEY_TRINO_URL (default http://localhost:8080). The scratch schema
iceberg.scratch_sql_lint is created for the run and dropped afterwards; it is never shared with other tasks.
"""

from __future__ import annotations

import os
import socket
import time
from urllib.parse import urlparse

import pytest

from starkey_api.core.trino import TrinoClient
from starkey_api.features.sql_lint.service import SqlLintService
from starkey_api.testing import make_ctx

TRINO_URL = os.environ.get("STARKEY_TRINO_URL", "http://localhost:8080")
SCRATCH = "iceberg.scratch_sql_lint"


def _trino_up() -> bool:
    u = urlparse(TRINO_URL)
    try:
        with socket.create_connection((u.hostname or "localhost", u.port or 8080), timeout=0.5):
            return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not _trino_up(), reason=f"Trino not reachable at {TRINO_URL}")


@pytest.fixture
async def live():
    trino = TrinoClient(TRINO_URL)
    setup = await trino.execute(f"CREATE SCHEMA IF NOT EXISTS {SCRATCH}", user="starkey", source="starkey-sql_lint")
    assert setup.error is None, setup.error
    made = await trino.execute(f"CREATE TABLE {SCRATCH}.t1 (a integer)", user="starkey", source="starkey-sql_lint")
    assert made.error is None, made.error
    try:
        yield SqlLintService(make_ctx(trino=trino)), trino
    finally:
        await trino.execute(f"DROP SCHEMA IF EXISTS {SCRATCH} CASCADE", user="starkey", source="starkey-sql_lint")
        await trino.aclose()


async def test_misspelled_table_is_an_error_with_trino_position(live):
    svc, _ = live
    out = await svc.check(["SELECT *\nFROM tpch.tiny.ordrs"], catalog="tpch", schema="tiny")
    errs = [d for d in out["diagnostics"] if d["severity"] == "error"]
    assert len(errs) == 1 and errs[0]["idx"] == 0
    assert errs[0]["line"] == 2 and errs[0]["col"] == 6  # "FROM " is 5 characters on line 2
    assert "ordrs" in errs[0]["message"]


async def test_ctas_reads_and_writes_without_creating_the_target(live):
    svc, trino = live
    sql = f"CREATE TABLE {SCRATCH}.out AS SELECT nationkey, name FROM tpch.tiny.nation"
    out = await svc.check([sql], catalog="iceberg", schema="scratch_sql_lint")
    assert out["diagnostics"] == []
    assert out["io"] == [{"idx": 0, "reads": ["tpch.tiny.nation"], "writes": "iceberg.scratch_sql_lint.out"}]
    tables = await trino.execute(f"SHOW TABLES FROM {SCRATCH}", user="starkey", source="starkey-sql_lint")
    assert [r[0] for r in tables.rows] == ["t1"]


async def test_drop_and_delete_without_where_are_flagged(live):
    svc, _ = live
    out = await svc.check(
        [f"DROP TABLE {SCRATCH}.t1", f"DELETE FROM {SCRATCH}.t1"],
        catalog="iceberg",
        schema="scratch_sql_lint",
    )
    by_idx = {}
    for d in out["diagnostics"]:
        by_idx.setdefault(d["idx"], []).append(d)
    assert any("DROP" in d["message"] for d in by_idx.get(0, []))
    assert any("DELETE without WHERE" in d["message"] for d in by_idx.get(1, []))


async def test_ten_statements_finish_under_five_seconds(live):
    svc, _ = live
    stmts = [
        f"SELECT n.nationkey, r.name FROM tpch.tiny.nation n JOIN tpch.tiny.region r "
        f"ON n.regionkey = r.regionkey WHERE n.nationkey > {i}"
        for i in range(10)
    ]
    started = time.perf_counter()
    out = await svc.check(stmts, catalog="tpch", schema="tiny")
    assert time.perf_counter() - started < 5
    assert len(out["io"]) == 10 and out["diagnostics"] == []
    assert all(e["reads"] == ["tpch.tiny.nation", "tpch.tiny.region"] for e in out["io"])
