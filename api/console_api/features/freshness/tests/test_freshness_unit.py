from __future__ import annotations

from datetime import UTC, datetime, timedelta

from console_api.features.freshness import feeders
from console_api.features.freshness.service import FreshnessService, is_maintenance, split_fqn
from console_api.testing import FakeDb, FakeTrino, make_ctx

T0 = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)


def ev(**kw):
    base = {
        "query_id": "q1", "state": "FINISHED", "query_type": "INSERT", "user_name": "alice",
        "output_table": "iceberg.demo.t", "written_rows": 5, "end_time": T0, "sql": "INSERT INTO t VALUES 1",
        "completed_seq": 1,
    }
    base.update(kw)
    return base


def test_is_maintenance():
    assert is_maintenance("ALTER_TABLE_EXECUTE", None)
    assert is_maintenance("DATA_DEFINITION", "ALTER TABLE iceberg.demo.t EXECUTE optimize")
    assert is_maintenance(None, "  -- c\n alter table t\n execute expire_snapshots(retention_threshold => '7d')")
    assert not is_maintenance("INSERT", "INSERT INTO t SELECT 1")
    assert not is_maintenance("DATA_DEFINITION", "ALTER TABLE t ADD COLUMN x int")


def test_select_changes_filters():
    rows = [
        ev(query_id="a"),
        ev(query_id="b", state="FAILED", output_table="iceberg.demo.failed"),
        ev(query_id="c", written_rows=0, output_table="iceberg.demo.empty"),
        ev(query_id="d", query_type="ALTER_TABLE_EXECUTE", output_table="iceberg.demo.opt"),
        ev(query_id="e", query_type="DATA_DEFINITION", sql="ALTER TABLE iceberg.demo.o EXECUTE optimize",
           output_table="iceberg.demo.o"),
        ev(query_id="f", output_table=None),
        ev(query_id="g", end_time=T0 + timedelta(minutes=1)),
    ]
    out = feeders.select_changes(rows)
    assert list(out) == ["iceberg.demo.t"]
    assert out["iceberg.demo.t"]["query_id"] == "g"


async def test_event_upsert_and_maintenance_exclusion():
    db = FakeDb().when(r"core_watermarks", [{"value": 0}]).when(
        r"query_events_completed",
        [ev(), ev(query_id="opt", query_type="ALTER_TABLE_EXECUTE", completed_seq=2, output_table="iceberg.demo.o")],
    ).when(r"INSERT INTO freshness_tables", rowcount=1).when(r"freshness_settings", [])
    ctx = make_ctx(db=db)
    svc = FreshnessService(ctx)
    seen, n = await feeders.process_events(ctx, svc)
    assert (seen, n) == (2, 1)
    ups = db.calls(r"INSERT INTO freshness_tables")
    assert len(ups) == 1
    assert ups[0][1] == ("iceberg", "demo", "t", T0, "alice", "q1")
    assert "'event'" in ups[0][0]
    # watermark advanced past both rows (maintenance rows are consumed, just ignored)
    wm = db.calls(r"INSERT INTO core_watermarks")
    assert wm and wm[0][1][1] == 2


def test_batched_sql():
    sql = feeders.batched_sql("iceberg", [("demo", f"t{i}") for i in range(20)])
    assert sql.count("UNION ALL") == 19
    assert '"iceberg"."demo"."t0$snapshots"' in sql
    assert "operation IN ('append','overwrite','delete')" in sql
    assert "max_by(snapshot_id, committed_at)" in sql
    assert [len(c) for c in feeders.chunks(list(range(45)), feeders.BATCH_SIZE)] == [20, 20, 5]


async def test_scan_batches_and_survives_errors():
    tables = [["demo", f"t{i}", "BASE TABLE"] for i in range(25)] + [["demo", "v1", "VIEW"]]
    trino = FakeTrino()
    trino.when(r"system\.metadata\.catalogs", ["catalog_name"], [["iceberg"]])
    trino.when(r"information_schema\.tables", ["s", "t", "ty"], tables)
    # batch 1 (t0..t19) errors as a whole; per-table fallback: t3 errors, others fine
    trino.when(r"t(\d+)\$snapshots", ["s", "t", "ts", "sid"], [["demo", "tX", 1766052000.0, 42]])
    trino.when(r"t3\$snapshots", error="corrupt")
    trino.when(r"UNION ALL", error="boom")
    db = FakeDb().when(r"INSERT INTO freshness_tables", rowcount=1).when(r"UPDATE freshness_tables", rowcount=0)
    ctx = make_ctx(db=db, trino=trino)
    res = await feeders.scan_once(ctx, FreshnessService(ctx))
    assert res["catalogs"]["iceberg"]["tables"] == 25
    assert res["catalogs"]["iceberg"]["views"] == 1
    snaps = [c for c in db.calls(r"INSERT INTO freshness_tables") if "'view'" not in c[0]]
    assert len(snaps) >= 20  # t3 failed, the rest went through the fallback
    assert all(c[1][4] == 42 for c in snaps)
    assert {c["source"] for c in trino.calls} == {"console-internal"}
    assert db.calls(r"UPDATE freshness_tables SET dropped = true")


async def test_view_uses_lineage_when_available():
    trino = FakeTrino()
    trino.when(r"system\.metadata\.catalogs", ["c"], [["iceberg"]])
    trino.when(r"information_schema\.tables", ["s", "t", "ty"], [["demo", "v1", "VIEW"]])

    class Lineage:
        async def upstream(self, fqn, depth):
            return [{"fqn": "iceberg.demo.a", "kind": "table", "distance": 1}]

    db = FakeDb().when(r"max\(last_data_change_at\)", [{"max": T0}]).when(r"INSERT INTO freshness_tables", rowcount=1)
    ctx = make_ctx(db=db, trino=trino)
    ctx.registry.register("service", "lineage", Lineage())
    await feeders.scan_once(ctx, FreshnessService(ctx))
    ins = db.calls(r"INSERT INTO freshness_tables")
    assert ins[0][1] == ("iceberg", "demo", "v1", T0, T0)


async def test_view_without_lineage_is_null():
    trino = FakeTrino()
    trino.when(r"system\.metadata\.catalogs", ["c"], [["iceberg"]])
    trino.when(r"information_schema\.tables", ["s", "t", "ty"], [["demo", "v1", "VIEW"]])
    db = FakeDb().when(r"INSERT INTO freshness_tables", rowcount=1)
    ctx = make_ctx(db=db, trino=trino)
    await feeders.scan_once(ctx, FreshnessService(ctx))
    assert db.calls(r"INSERT INTO freshness_tables")[0][1][3] is None


async def test_stamp_respects_setting_and_allowlist():
    trino = FakeTrino().when(r"table_comments", ["comment"], [["hello"]])
    db = FakeDb().when(r"UPDATE freshness_tables SET last_stamped_at", [{"?column?": 1}])
    ctx = make_ctx(db=db, trino=trino)
    svc = FreshnessService(ctx)
    assert not await svc.maybe_stamp("iceberg.demo.t", T0, {"stamp_comments": False, "stamp_schemas": ["demo"]})
    assert not await svc.maybe_stamp("iceberg.demo.t", T0, {"stamp_comments": True, "stamp_schemas": ["other"]})
    assert await svc.maybe_stamp("iceberg.demo.t", T0, {"stamp_comments": True, "stamp_schemas": ["demo"]})
    comment = [c for c in trino.calls if c["sql"].startswith("COMMENT ON TABLE")][0]["sql"]
    assert 'hello [console:{"last_refreshed":"2026-12-18T10:00:00Z"}]' in comment


async def test_stamp_rate_limited():
    trino = FakeTrino()
    db = FakeDb()  # UPDATE .. RETURNING yields no row -> claimed by someone within the hour
    ctx = make_ctx(db=db, trino=trino)
    on = {"stamp_comments": True, "stamp_schemas": ["demo"]}
    assert not await FreshnessService(ctx).maybe_stamp("iceberg.demo.t", T0, on)
    assert not trino.calls


def test_split_fqn():
    assert split_fqn("a.b.c") == ("a", "b", "c")
    assert split_fqn("a.b") is None
