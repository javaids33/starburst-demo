"""Unit tests for R5-R9: each rule has a firing and a non-firing fixture."""

from __future__ import annotations

from console_api.features.tuning_advisor.router import allowlisted
from console_api.features.tuning_advisor.rules import (
    Window,
    discover,
    r5_small_files,
    r6_jdbc,
    r7_rw_ratio,
    r8_snapshots,
    r9_partitioning,
)
from console_api.testing import FakeDb, make_ctx
from console_api.testing.trino import FakeTrino

W = Window(hours=24)
GB = 1024**3
SAMPLES = [{"query_id": f"q{i}", "wall_s": 10.0, "physical_input_bytes": 5 * GB, "written_bytes": 7,
            "query_type": "SELECT"} for i in range(5)]


def test_discover_includes_r5_to_r9():
    ids = [m.RULE_ID for m in discover()]
    assert {"R5", "R6", "R7", "R8", "R9"} <= set(ids)


def _r5(files: int, avg: float):
    db = FakeDb().when("unnest\\(tables\\)", [{"table_fqn": "iceberg.s.t", "n": 9}])
    db.when("ORDER BY wall_s DESC", SAMPLES)
    return make_ctx(db=db, trino=FakeTrino().when("\\$files", rows=[[files, avg]]))


async def test_r5_fires_on_small_files_and_not_on_large():
    out = await r5_small_files.evaluate(_r5(200, 2 * 1024**2), W)
    assert len(out) == 1 and out[0].scope_name == "iceberg.s.t" and len(out[0].evidence) >= 3
    assert out[0].suggested_change["sql"] == 'ALTER TABLE "iceberg"."s"."t" EXECUTE optimize'
    assert allowlisted(out[0].suggested_change["sql"])
    assert "target" in out[0].recommendation
    assert await r5_small_files.evaluate(_r5(200, 128 * 1024**2), W) == []
    assert await r5_small_files.evaluate(_r5(3, 1024**2), W) == []


async def test_r5_skips_non_iceberg():
    ctx = _r5(200, 1024**2)
    ctx.trino.when("\\$files", error="Table not found")
    assert await r5_small_files.evaluate(ctx, W) == []


def _r6(bytes_: int, connector: str = "postgresql"):
    db = FakeDb().when("unnest\\(catalogs\\)", [{"catalog": "pg", "n": 8, "bytes": bytes_}])
    db.when("ORDER BY physical_input_bytes DESC", SAMPLES)
    trino = FakeTrino().when("system.metadata.catalogs", rows=[[connector]])
    return make_ctx(db=db, trino=trino)


async def test_r6_fires_for_jdbc_and_not_for_small_or_non_jdbc():
    out = await r6_jdbc.evaluate(_r6(20 * GB), W)
    assert len(out) == 1 and out[0].scope_type == "catalog" and out[0].severity == "warning"
    assert "system.query" in out[0].recommendation and len(out[0].evidence) >= 3
    assert await r6_jdbc.evaluate(_r6(20 * GB, "iceberg"), W) == []
    assert await r6_jdbc.evaluate(make_ctx(db=FakeDb()), W) == []


async def test_r6_reads_pool_size_from_catalog_definition(monkeypatch):
    from console_api.features.catalogs_admin import service

    async def fake_get(self, name, redacted=True):
        return {"connector": "mysql", "properties": {"connection-pool.max-size": "42"}}

    monkeypatch.setattr(service.CatalogsAdminService, "get_definition", fake_get)
    out = await r6_jdbc.evaluate(_r6(2 * GB, "unused"), W)
    assert out[0].evidence[0]["pool"] == {"connection-pool.max-size": "42"}
    assert "42" in out[0].recommendation


def _r7(read: int, written: int):
    db = FakeDb().when("unnest\\(catalogs\\)", [{"catalog": "iceberg", "n": 10, "read_bytes": read}])
    db.when("output_table IS NOT NULL AND written_bytes", [{"catalog": "iceberg", "n": 5, "written_bytes": written}])
    db.when("ORDER BY COALESCE", SAMPLES)
    return make_ctx(db=db)


async def test_r7_write_heavy_read_heavy_and_balanced():
    w = await r7_rw_ratio.evaluate(_r7(GB // 10, 20 * GB), W)
    assert len(w) == 1 and "write-dominated" in w[0].title and len(w[0].evidence) >= 3
    r = await r7_rw_ratio.evaluate(_r7(50 * GB, 0), W)
    assert len(r) == 1 and "read-dominated" in r[0].title
    assert await r7_rw_ratio.evaluate(_r7(10 * GB, 5 * GB), W) == []
    assert await r7_rw_ratio.evaluate(make_ctx(db=FakeDb()), W) == []


def _r8(count: int):
    db = FakeDb().when("unnest\\(tables\\)", [{"table_fqn": "iceberg.s.t", "n": 9}])
    db.when("ORDER BY end_time DESC", SAMPLES)
    return make_ctx(db=db, trino=FakeTrino().when("\\$snapshots", rows=[[count]]))


async def test_r8_fires_over_100_snapshots_and_not_below():
    out = await r8_snapshots.evaluate(_r8(250), W)
    assert len(out) == 1 and len(out[0].evidence) >= 3
    sql = out[0].suggested_change["sql"]
    assert "expire_snapshots(retention_threshold => '7d')" in sql and allowlisted(sql)
    assert await r8_snapshots.evaluate(_r8(100), W) == []


def _r9(partitioning: str | None = None, sqls: list[str] | None = None, skew=None):
    sqls = sqls or [
        f"SELECT count(*) FROM iceberg.s.orders WHERE orderdate >= DATE '2024-0{i + 1}-01' "
        f"AND orderdate < DATE '2024-0{i + 2}-01'"
        for i in range(6)
    ]
    db = FakeDb().when("unnest\\(tables\\)", [{"table_fqn": "iceberg.s.orders", "n": len(sqls)}])
    db.when("LIMIT 200", [{"query_id": f"q{i}", "sql": s} for i, s in enumerate(sqls)])
    ddl = "CREATE TABLE iceberg.s.orders (orderdate date, custkey bigint)\nWITH (format = 'PARQUET'"
    ddl += f", partitioning = ARRAY[{partitioning}])" if partitioning else ")"
    trino = FakeTrino()
    trino.when("SHOW CREATE TABLE", rows=[[ddl]])
    trino.when("information_schema.columns", rows=[["orderdate", "date"], ["custkey", "bigint"]])
    if skew:
        trino.when("\\$partitions", rows=[[10, skew * 100, 100.0]])
    return make_ctx(db=db, trino=trino)


async def test_r9_suggests_day_orderdate():
    out = await r9_partitioning.evaluate(_r9(), W)
    assert len(out) == 1 and out[0].scope_name == "iceberg.s.orders"
    assert out[0].suggested_change["to"] == ["day(orderdate)"]
    assert "day(orderdate)" in out[0].suggested_change["sql"] and len(out[0].evidence) >= 3


async def test_r9_equality_column_gets_bucket():
    sqls = [f"SELECT * FROM iceberg.s.orders o WHERE o.custkey = {i}" for i in range(6)]
    out = await r9_partitioning.evaluate(_r9(sqls=sqls), W)
    assert out[0].suggested_change["to"] == ["bucket(16, custkey)"]


async def test_r9_no_finding_when_already_partitioned_or_unfiltered():
    assert await r9_partitioning.evaluate(_r9("'day(orderdate)'"), W) == []
    assert await r9_partitioning.evaluate(_r9(sqls=["SELECT * FROM iceberg.s.orders"] * 6), W) == []


async def test_r9_skew_suggests_secondary_bucket():
    out = await r9_partitioning.evaluate(_r9("'day(orderdate)'", skew=50), W)
    assert len(out) == 1 and "skewed" in out[0].title
    assert out[0].suggested_change["to"][0] == "day(orderdate)"


async def test_r9_skips_unpartitionable_tables():
    ctx = _r9()
    ctx.db.when(r"unnest\(tables\)", [{"table_fqn": t, "n": 6} for t in (
        "tpch.tiny.nation", "iceberg.information_schema.columns", "system.metadata.table_comments")])
    assert await r9_partitioning.evaluate(ctx, W) == []
    # a table whose DDL has no WITH (format = ..) is not Iceberg/Hive
    ctx2 = _r9()
    ctx2.trino = FakeTrino().when("SHOW CREATE TABLE", rows=[["CREATE TABLE iceberg.s.orders (orderdate date)"]])
    assert await r9_partitioning.evaluate(ctx2, W) == []


def test_predicate_columns_handles_joins_and_aliases():
    sql = ("SELECT * FROM iceberg.s.orders o JOIN iceberg.s.cust c ON o.custkey = c.id "
           "WHERE o.orderdate BETWEEN DATE '2024-01-01' AND DATE '2024-02-01' AND c.region = 'x'")
    assert r9_partitioning.predicate_columns(sql, "iceberg.s.orders") == {"custkey": "eq", "orderdate": "range"}
    assert r9_partitioning.predicate_columns("not sql ((", "iceberg.s.orders") == {}


async def test_r5_r8_inspect_tables_beyond_the_busiest_few():
    def tables(sql, args):
        return [{"table_fqn": f"iceberg.s.t{i}", "n": 100 - i} for i in range(min(args[-1], 60))]

    for mod, pat, row in ((r5_small_files, r"\$files", [24, 1024**2]), (r8_snapshots, r"\$snapshots", [500])):
        db = FakeDb().when(r"unnest\(tables\)", tables).when("ORDER BY (wall_s|end_time) DESC", SAMPLES)
        trino = FakeTrino().when(pat, rows=[row])
        out = await mod.evaluate(make_ctx(db=db, trino=trino), W)
        assert len(out) == 60, mod.__name__


def test_r9_excludes_advisor_probes_and_scans_many_tables():
    assert r9_partitioning.MAX_TABLES >= 100
    for q in (r9_partitioning.TABLES_SQL, r9_partitioning.QUERIES_SQL):
        assert "source IS DISTINCT FROM 'console-tuning_advisor'" in q
