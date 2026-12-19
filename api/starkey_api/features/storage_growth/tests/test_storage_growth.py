"""storage_growth unit tests: FakeTrino for the sampler, FakeDb for the read API, real Postgres for SQL."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from starkey_api.core.trino import TrinoError
from starkey_api.features.storage_growth import service
from starkey_api.features.storage_growth.service import (
    list_tables,
    pick_round_robin,
    sample_all,
    sample_interval_s,
    sample_table,
    store_rows,
)
from starkey_api.testing.db import FakeDb, app_client, make_ctx
from starkey_api.testing.trino import FakeTrino

FILES_OK = [["sum", "1", "2", "3"]]


def _trino(tables: list[tuple[str, str]] | None = None) -> FakeTrino:
    t = FakeTrino()
    t.when(r"system\.metadata\.catalogs", ["catalog_name"], [["iceberg"]])
    t.when(r"information_schema\.tables", ["table_schema", "table_name"], [list(x) for x in (tables or [])])
    return t


def _table(t: FakeTrino, schema: str, name: str, total: int, files: int, small: int, snaps: int = 2,
           location: str | None = None) -> None:
    rx = rf'"{schema}"\."{name}\$'
    t.when(rf"SELECT coalesce.*\"iceberg\".{rx}files\"", ["a", "b", "c", "d"], [[total, files, files * 10, small]])
    t.when(rf"count\(\*\) FROM \"iceberg\".{rx}snapshots\"", ["n"], [[snaps]])
    rows = [["location", location]] if location else []
    t.when(rf"SELECT key, value FROM \"iceberg\".{rx}properties\"", ["key", "value"], rows)


# ---------------------------------------------------------------- sampler


async def test_sample_table_reads_files_snapshots_and_location():
    t = _trino()
    _table(t, "s", "orders", total=5000, files=4, small=3, snaps=7, location="s3://wh/s/orders")
    got = await sample_table(t, "iceberg", "s", "orders")
    assert got == {
        "total_bytes": 5000,
        "file_count": 4,
        "record_count": 40,
        "snapshot_count": 7,
        "small_file_count": 3,
        "location": "s3://wh/s/orders",
    }
    files_sql = next(c["sql"] for c in t.calls if "$files" in c["sql"])
    assert "count_if(file_size_in_bytes < 33554432)" in files_sql
    assert all(c["source"] == "starkey-internal" for c in t.calls)


async def test_sample_table_empty_table_yields_zeros_and_null_location():
    t = _trino()
    t.when(r"\$files\"", ["a", "b", "c", "d"], [[None, 0, None, 0]])
    t.when(r"\$snapshots\"", ["n"], [[1]])
    got = await sample_table(t, "iceberg", "s", "empty")
    assert got["total_bytes"] == 0 and got["record_count"] == 0 and got["location"] is None


async def test_sample_all_stores_each_table_and_schema_totals_match():
    t = _trino([("s", "a"), ("s", "b"), ("x", "c")])
    _table(t, "s", "a", total=100, files=1, small=1)
    _table(t, "s", "b", total=250, files=2, small=0)
    _table(t, "x", "c", total=7, files=1, small=1)
    db = FakeDb()
    ctx = make_ctx(db=db, trino=t)
    now = datetime(2026, 12, 18, 12, tzinfo=UTC)
    result = await sample_all(ctx, now)
    assert result["stored"] == 3 and result["failed"] == []
    # FakeDb records executemany as one execution per row
    args = [c[1] for c in db.executed if "INSERT INTO storage_growth_samples" in c[0]]
    by_table = {(a[1], a[2], a[3]): a for a in args}
    assert by_table[("iceberg", "s", "a")][4] == 100
    assert by_table[("iceberg", "s", "b")][4] == 250
    schema_s = sum(a[4] for k, a in by_table.items() if k[1] == "s")
    assert schema_s == 350
    assert len(args) == 3
    assert all(a[0] == now for a in args)


async def test_one_failing_table_does_not_abort_the_run():
    t = _trino([("s", "good"), ("s", "bad")])
    _table(t, "s", "good", total=10, files=1, small=0)
    t.when(r'"s"\."bad\$files"', error=TrinoError("boom", "GENERIC_INTERNAL_ERROR", "INTERNAL_ERROR"))
    db = FakeDb()
    result = await sample_all(make_ctx(db=db, trino=t), datetime.now(UTC))
    assert result["stored"] == 1
    assert result["failed"] == ["iceberg.s.bad"]


async def test_missing_trino_reports_error_without_raising():
    result = await sample_all(make_ctx(db=FakeDb(), trino=None))
    assert result["stored"] == 0 and "trino" in result["error"]


async def test_list_tables_asks_only_for_base_tables_of_iceberg_catalogs():
    t = _trino([("s", "t1")])
    out = await list_tables(t)
    assert out == [("iceberg", "s", "t1")]
    info_sql = next(c["sql"] for c in t.calls if "information_schema.tables" in c["sql"])
    assert "table_type = 'BASE TABLE'" in info_sql


def test_round_robin_covers_all_tables_across_runs(monkeypatch):
    monkeypatch.setattr(service, "_cursor", 0)
    tables = [("c", "s", f"t{i}") for i in range(7)]
    seen: list[str] = []
    for _ in range(3):
        seen += [t[2] for t in pick_round_robin(tables, cap=3)]
    assert set(seen) == {f"t{i}" for i in range(7)}
    assert len(pick_round_robin(tables, cap=500)) == 7


def test_sample_interval_reads_minutes_env(monkeypatch):
    monkeypatch.setenv("STARKEY_STORAGE_SAMPLE_MINUTES", "15")
    assert sample_interval_s() == 900
    monkeypatch.setenv("STARKEY_STORAGE_SAMPLE_MINUTES", "junk")
    assert sample_interval_s() == 3600


# ---------------------------------------------------------------- read API (FakeDb)


SAMPLE_ROW = {
    "catalog": "iceberg", "schema_name": "s", "table_name": "a",
    "sampled_at": datetime(2026, 12, 18, tzinfo=UTC), "total_bytes": 1000, "file_count": 10,
    "record_count": 5, "snapshot_count": 3, "small_file_count": 4, "location": "s3://x",
    "base_bytes": 400,
}


async def test_top_by_growth_reports_growth_and_small_file_ratio():
    db = FakeDb().when(r"FROM storage_growth_latest l", [SAMPLE_ROW]).when(r"count\(\*\)::int AS n", [{"n": 1}])
    async with app_client(["storage_growth"], db=db, trino=_trino(), user="alice") as client:
        r = await client.get("/api/v1/storage_growth/top", params={"by": "growth_7d", "limit": 5})
    assert r.status_code == 200
    body = r.json()
    item = body["items"][0]
    assert body["total"] == 1 and body["by"] == "growth_7d"
    assert item["fqn"] == "iceberg.s.a"
    assert item["growth_7d_bytes"] == 600
    assert item["small_file_ratio"] == 0.4
    assert any("NULLS LAST" in c[0] for c in db.calls())


async def test_top_growth_is_null_with_fewer_than_two_samples():
    row = dict(SAMPLE_ROW, base_bytes=None)
    db = FakeDb().when(r"FROM storage_growth_latest l", [row]).when(r"count\(\*\)::int AS n", [{"n": 1}])
    async with app_client(["storage_growth"], db=db, trino=_trino(), user="alice") as client:
        r = await client.get("/api/v1/storage_growth/top")
    assert r.json()["items"][0]["growth_7d_bytes"] is None


async def test_series_requires_scope_and_returns_points():
    point = {"sampled_at": datetime(2026, 12, 18, tzinfo=UTC), "total_bytes": 350, "file_count": 3,
             "record_count": 30, "snapshot_count": 4, "small_file_count": 1, "tables": 2}
    db = FakeDb().when(r"FROM storage_growth_samples WHERE", [point])
    async with app_client(["storage_growth"], db=db, trino=_trino(), user="alice") as client:
        assert (await client.get("/api/v1/storage_growth/series")).status_code == 400
        no_schema = {"catalog": "iceberg", "level": "schema"}
        assert (await client.get("/api/v1/storage_growth/series", params=no_schema)).status_code == 400
        scoped = {"catalog": "iceberg", "schema": "s", "level": "schema", "days": 30}
        r = await client.get("/api/v1/storage_growth/series", params=scoped)
    assert r.status_code == 200
    pts = r.json()["points"]
    assert pts[0]["total_bytes"] == 350 and pts[0]["tables"] == 2
    sql, args = db.calls("FROM storage_growth_samples WHERE")[0]
    assert "schema_name = %s" in sql and "table_name" not in sql
    assert args == ("iceberg", 30, "s")


async def test_sample_endpoint_is_admin_only():
    t = _trino([("s", "a")])
    _table(t, "s", "a", total=1, files=1, small=0)
    db = FakeDb()
    async with app_client(["storage_growth"], db=db, trino=t, user="alice") as client:
        assert (await client.post("/api/v1/storage_growth/sample")).status_code == 403
    async with app_client(["storage_growth"], db=db, trino=t, user="admin") as client:
        r = await client.post("/api/v1/storage_growth/sample")
    assert r.status_code == 200 and r.json()["stored"] == 1


# ---------------------------------------------------------------- SQL on real Postgres


@pytest.mark.pg_features("storage_growth")
async def test_growth_after_insert_and_resample(pg_db):
    now = datetime.now(UTC)
    earlier = now - timedelta(days=2)
    await store_rows(pg_db, [
        (earlier, "iceberg", "s", "a", 1000, 2, 10, 1, 0, "s3://a"),
        (earlier, "iceberg", "s", "b", 500, 1, 5, 1, 0, None),
        (now, "iceberg", "s", "a", 1800, 3, 15, 2, 1, "s3://a"),
        (now, "iceberg", "s", "b", 500, 1, 5, 1, 0, None),
    ])
    items, total = await service.top(pg_db, "growth_7d", 10)
    assert total == 2
    by = {i["table"]: i for i in items}
    assert by["a"]["growth_7d_bytes"] == 800
    assert by["b"]["growth_7d_bytes"] == 0
    assert items[0]["table"] == "a"  # largest growth first

    pts = await service.series(pg_db, "schema", "iceberg", "s", None, 30)
    assert len(pts) == 2
    assert pts[-1]["total_bytes"] == 2300 == 1800 + 500  # schema series equals the sum of its tables
    assert pts[-1]["tables"] == 2
    table_pts = await service.series(pg_db, "table", "iceberg", "s", "a", 30)
    assert [p["total_bytes"] for p in table_pts] == [1000, 1800]


@pytest.mark.pg_features("storage_growth")
async def test_growth_is_null_with_one_sample(pg_db):
    now = datetime.now(UTC)
    await store_rows(pg_db, [(now, "iceberg", "s", "solo", 42, 1, 1, 1, 0, None)])
    items, _ = await service.top(pg_db, "bytes", 5)
    assert items[0]["growth_7d_bytes"] is None and items[0]["total_bytes"] == 42


@pytest.mark.pg_features("storage_growth")
async def test_prune_keeps_newest_per_day_for_old_samples(pg_db):
    base = datetime.now(UTC) - timedelta(days=120)
    rows = [(base + timedelta(hours=h), "iceberg", "s", "a", h, 0, 0, 0, 0, None) for h in range(0, 24 * 3, 6)]
    rows.append((datetime.now(UTC), "iceberg", "s", "a", 9, 0, 0, 0, 0, None))  # recent, never pruned
    await store_rows(pg_db, rows)
    removed = await service.prune(pg_db, 90)
    kept = await pg_db.fetch("SELECT sampled_at FROM storage_growth_samples ORDER BY sampled_at")
    # 12 old samples over 3 days -> 3 kept (newest per day) + the recent one
    assert removed == len(rows) - 4
    assert len(kept) == 4
