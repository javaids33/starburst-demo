"""storage_bucket_usage unit tests: boto3 is stubbed, FakeDb for the read API, real Postgres for SQL."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from console_api.features.storage_bucket_usage import service
from console_api.features.storage_bucket_usage.service import (
    build_index,
    map_key,
    orphan_items,
    parse_location,
    sample_all,
    sample_interval_s,
    scan_bucket,
    store_rows,
)
from console_api.testing.db import FakeDb, app_client, make_ctx

LOCS = [
    {"catalog": "iceberg", "schema_name": "demo", "table_name": "t", "total_bytes": 300,
     "location": "s3://warehouse/demo/t-abc123"},
    {"catalog": "Iceberg", "schema_name": "demo", "table_name": "u", "total_bytes": 50,
     "location": "s3a://warehouse/demo/u-def456/"},
]


class StubS3:
    """boto3 client stub: list_objects_v2 paginates `objects` (key, size) by `page_size`."""

    def __init__(self, buckets: dict[str, list[tuple[str, int]]], page_size: int = 2):
        self.buckets = buckets
        self.page_size = page_size
        self.calls = 0

    def list_objects_v2(self, Bucket, ContinuationToken=None, **_):  # noqa: N803 (boto3 signature)
        self.calls += 1
        objs = self.buckets[Bucket]
        start = int(ContinuationToken or 0)
        chunk = objs[start:start + self.page_size]
        more = start + self.page_size < len(objs)
        page = {"Contents": [{"Key": k, "Size": s} for k, s in chunk], "IsTruncated": more}
        if more:
            page["NextContinuationToken"] = str(start + self.page_size)
        return page

    def list_buckets(self):
        return {"Buckets": [{"Name": b} for b in self.buckets]}


OBJECTS = [
    ("demo/t-abc123/data/a.parquet", 100),
    ("demo/t-abc123/data/b.parquet", 200),
    ("demo/t-abc123/metadata/m.json", 30),
    ("demo/u-def456/data/a.parquet", 50),
    ("demo/gone-zzz/data/x.parquet", 400),
    ("stray.txt", 5),
]


def test_parse_location_variants():
    assert parse_location("s3://b/a/b") == ("b", "a/b/")
    assert parse_location("s3a://b/a/b/") == ("b", "a/b/")
    assert parse_location("s3://b") == ("b", "")
    assert parse_location("file:///x") is None
    assert parse_location(None) is None


def test_map_key_uses_deepest_location_not_fixed_depth():
    locs = {"demo/t-abc123/": "iceberg.demo.t", "demo/": "iceberg.other.x"}
    assert map_key("demo/t-abc123/data/a.parquet", locs) == ("demo/t-abc123/", "iceberg.demo.t")
    assert map_key("demo/zzz/data/a.parquet", locs) == ("demo/", "iceberg.other.x")
    assert map_key("lonely/a/b/c.parquet", {}) == ("lonely/a/", None)
    assert map_key("stray.txt", {}) == ("", None)


def test_build_index_lowercases_fqn_and_groups_by_bucket():
    idx = build_index(LOCS)
    assert idx == {"warehouse": {"demo/t-abc123/": "iceberg.demo.t", "demo/u-def456/": "iceberg.demo.u"}}


def test_scan_bucket_maps_by_location_and_aggregates():
    s3 = StubS3({"warehouse": OBJECTS})
    res = scan_bucket(s3, "warehouse", build_index(LOCS)["warehouse"])
    assert s3.calls == 3  # paginated
    assert res["truncated"] is False and res["objects"] == 6
    assert res["rows"]["demo/t-abc123/"] == ["iceberg.demo.t", 3, 330]
    assert res["rows"]["demo/u-def456/"] == ["iceberg.demo.u", 1, 50]
    assert res["rows"]["demo/gone-zzz/"] == [None, 1, 400]
    assert res["rows"][""] == [None, 1, 5]
    assert sum(r[2] for r in res["rows"].values()) == sum(s for _, s in OBJECTS)


def test_scan_bucket_truncates_at_cap():
    s3 = StubS3({"b": [(f"x/y/{i}", 1) for i in range(10)]}, page_size=3)
    res = scan_bucket(s3, "b", {}, cap=7)
    assert res["truncated"] is True and res["objects"] == 7
    assert res["rows"]["x/y/"][1:] == [7, 7]


def test_scan_bucket_exactly_at_cap_is_not_truncated():
    s3 = StubS3({"b": [(f"x/y/{i}", 1) for i in range(6)]}, page_size=3)
    res = scan_bucket(s3, "b", {}, cap=6)
    assert res["truncated"] is False and res["objects"] == 6


async def test_sample_all_stores_rows_and_survives_a_failing_bucket(monkeypatch):
    s3 = StubS3({"warehouse": OBJECTS})
    monkeypatch.setattr(service, "make_s3_client", lambda settings: s3)
    monkeypatch.setenv("CONSOLE_S3_BUCKETS", "missing")
    db = FakeDb().when(r"FROM storage_growth_latest", LOCS)
    ctx = make_ctx(db=db)
    now = datetime(2026, 12, 18, 3, tzinfo=UTC)
    result = await sample_all(ctx, now)
    assert result["error"] is None and result["failed"] == ["missing"]
    assert result["stored"] == 4
    stored = [c[1] for c in db.executed if "INSERT INTO storage_bucket_usage_samples" in c[0]]
    assert len(stored) == 4 and all(a[0] == now and a[1] == "warehouse" for a in stored)
    assert {a[2]: a[3] for a in stored}["demo/t-abc123/"] == "iceberg.demo.t"


async def test_sample_all_reports_client_error(monkeypatch):
    def boom(settings):
        raise RuntimeError("no credentials")

    monkeypatch.setattr(service, "make_s3_client", boom)
    result = await sample_all(make_ctx(db=FakeDb()))
    assert result["stored"] == 0 and "no credentials" in result["error"]


def test_sample_interval_reads_hours_env(monkeypatch):
    assert sample_interval_s() == 86400
    monkeypatch.setenv("CONSOLE_BUCKET_SAMPLE_HOURS", "6")
    assert sample_interval_s() == 21600
    monkeypatch.setenv("CONSOLE_BUCKET_SAMPLE_HOURS", "junk")
    assert sample_interval_s() == 86400


def _row(prefix, fqn, count, size, live=None, truncated=False):
    return {"bucket": "warehouse", "prefix": prefix, "fqn": fqn, "object_count": count, "total_bytes": size,
            "truncated": truncated, "sampled_at": datetime(2026, 12, 18, tzinfo=UTC), "live_bytes": live}


def test_orphan_items_excludes_zero_difference_and_generates_sql():
    items = orphan_items([
        _row("demo/t-abc123/", "iceberg.demo.t", 3, 330, live=300),
        _row("demo/u-def456/", "iceberg.demo.u", 1, 50, live=50),  # zero difference: excluded
        _row("demo/v-1/", "iceberg.demo.v", 1, 10, live=99),  # negative (stale sample): excluded
        _row("demo/gone-zzz/", None, 1, 400),
        _row("", None, 0, 0),
    ])
    assert [i["orphan_bytes"] for i in items] == [400, 30]
    t = items[1]
    assert t["fqn"] == "iceberg.demo.t" and t["kind"] == "table"
    assert t["sql"] == "ALTER TABLE iceberg.demo.t EXECUTE remove_orphan_files(retention_threshold => '7d')"
    assert items[0]["kind"] == "unmapped" and items[0]["sql"] is None


async def test_api_orphans_series_buckets_and_admin_sample(monkeypatch):
    db = (
        FakeDb()
        .when(r"LEFT JOIN storage_growth_latest", [_row("demo/t-abc123/", "iceberg.demo.t", 3, 330, live=300)])
        .when(r"GROUP BY sampled_at", [{"sampled_at": datetime(2026, 12, 18, tzinfo=UTC), "object_count": 6,
                                        "total_bytes": 785, "truncated": False, "prefixes": 4}])
        .when(r"GROUP BY s.bucket", [{"bucket": "warehouse", "sampled_at": datetime(2026, 12, 18, tzinfo=UTC),
                                      "object_count": 6, "total_bytes": 785, "truncated": True}])
        .when(r"FROM storage_growth_latest\s+WHERE location", LOCS)
    )
    monkeypatch.setattr(service, "make_s3_client", lambda s: StubS3({"warehouse": OBJECTS}))
    feats = ["storage_growth", "storage_bucket_usage"]
    async with app_client(feats, db=db, user="alice") as client:
        r = await client.get("/api/v1/storage_bucket_usage/orphans")
        assert r.status_code == 200
        body = r.json()
        assert body["executed"] is False and body["total_orphan_bytes"] == 30
        assert "remove_orphan_files" in body["items"][0]["sql"]

        assert (await client.get("/api/v1/storage_bucket_usage/series")).status_code == 400
        r = await client.get("/api/v1/storage_bucket_usage/series", params={"bucket": "warehouse", "prefix": "demo/"})
        assert r.json()["points"][0]["total_bytes"] == 785
        sql, args = db.calls("GROUP BY sampled_at")[0]
        assert "starts_with(prefix, %s)" in sql and args == ("warehouse", 30, "demo/")

        r = await client.get("/api/v1/storage_bucket_usage/buckets")
        assert r.json()["items"][0]["truncated"] is True
        assert (await client.post("/api/v1/storage_bucket_usage/sample")).status_code == 403
    async with app_client(feats, db=db, user="admin") as client:
        r = await client.post("/api/v1/storage_bucket_usage/sample")
    assert r.status_code == 200 and r.json()["stored"] == 4


@pytest.mark.pg_features("storage_growth", "storage_bucket_usage")
async def test_orphans_sql_on_postgres(pg_db):
    now = datetime.now(UTC)
    await pg_db.execute(
        "INSERT INTO storage_growth_samples (sampled_at, catalog, schema_name, table_name, total_bytes, location) "
        "VALUES (%s, 'iceberg', 'demo', 't', 300, 's3://warehouse/demo/t-abc123')", now)
    await pg_db.execute(
        "INSERT INTO storage_growth_samples (sampled_at, catalog, schema_name, table_name, total_bytes, location) "
        "VALUES (%s, 'iceberg', 'demo', 'u', 50, 's3://warehouse/demo/u-def456')", now)
    old = now - timedelta(days=1)
    await store_rows(pg_db, [(old, "warehouse", "demo/t-abc123/", "iceberg.demo.t", 1, 9999, False)])
    await store_rows(pg_db, [
        (now, "warehouse", "demo/t-abc123/", "iceberg.demo.t", 3, 330, False),
        (now, "warehouse", "demo/u-def456/", "iceberg.demo.u", 1, 50, False),
        (now, "warehouse", "demo/gone-zzz/", None, 1, 400, False),
    ])
    items = await service.orphans(pg_db)
    assert [(i["prefix"], i["orphan_bytes"]) for i in items] == [("demo/gone-zzz/", 400), ("demo/t-abc123/", 30)]
    pts = await service.series(pg_db, "warehouse", None, 30)
    assert [p["total_bytes"] for p in pts] == [9999, 780]
    assert (await service.series(pg_db, "warehouse", "demo/u", 30))[0]["total_bytes"] == 50
    assert (await service.buckets(pg_db))[0]["total_bytes"] == 780
    assert await service.prune(pg_db, retention_days=0) >= 1
