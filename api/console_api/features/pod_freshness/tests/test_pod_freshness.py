"""Unit tests: FakeTrino for snapshot reads, FakeDb for storage and the HTTP API."""

from __future__ import annotations

from datetime import UTC, datetime

from console_api.features.pod_freshness.service import classify, compute_lag, sample_all
from console_api.testing.db import FakeDb, app_client, make_ctx
from console_api.testing.trino import FakeTrino

NOW = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)
T = NOW.timestamp()
POD = "7b1e3c52-9d1a-4f3e-8a57-2c6f0e9d1a11"


class FakeRegistry:
    def __init__(self, tables):
        self.tables = tables

    async def list_tables(self):
        return self.tables


def _ctx(tables, snaps):
    trino = FakeTrino()
    # head query (LIMIT 1) registered first, history (LIMIT 1000) later so it wins when matched
    trino.when(r'"demo"\."t\$snapshots".*LIMIT 1$', ["a", "b", "c"], [[snaps[0][0], "x", snaps[0][1]]])
    trino.when(r'"demo"\."t\$snapshots".*LIMIT 1000', ["a", "b", "c"], [[s, "x", ts] for s, ts in snaps])
    db = FakeDb().when(r"FROM pod_freshness_settings", [{"lagging_s": 60, "stale_s": 600}])
    ctx = make_ctx(db=db, trino=trino)
    ctx.registry.register("service", "pod_registry", FakeRegistry(tables))
    return ctx, db, trino


def _tbl(served, name="t", schema="demo"):
    return {"pod_id": POD, "schema": schema, "table": name, "served_snapshot_id": served}


def _stored(db):
    calls = db.calls(r"INSERT INTO pod_freshness_samples")
    assert calls
    return calls[-1]


def _all(db):
    return [c[1] for c in db.calls(r"INSERT INTO pod_freshness_samples")]


def test_classify_thresholds():
    assert classify(0, 0.0, 60, 600) == "fresh"
    assert classify(1, 5.0, 60, 600) == "fresh"
    assert classify(1, 60.0, 60, 600) == "lagging"
    assert classify(2, 600.0, 60, 600) == "stale"
    assert classify(None, None, 60, 600) == "unknown"


def test_compute_lag():
    snaps = [(3, T - 10), (2, T - 100), (1, T - 500)]
    assert compute_lag(3, snaps, T) == (0, 0.0)
    assert compute_lag(2, snaps, T) == (1, 10.0)
    assert compute_lag(1, snaps, T) == (2, 100.0)
    assert compute_lag(99, snaps, T) == (None, None)
    assert compute_lag(None, snaps, T) == (None, None)


async def test_head_served_is_fresh_lag_zero():
    ctx, db, trino = _ctx([_tbl(3)], [(3, T - 10), (2, T - 100)])
    res = await sample_all(ctx, NOW)
    assert res["stored"] == 1
    rows = _stored(db)[1]
    assert rows[:3] == (POD, "demo", "t")
    assert rows[3:8] == (3, 3, 0, 0.0, "fresh")
    assert all(c["source"] == "console-internal" for c in trino.calls)
    assert len(trino.calls) == 1  # no history needed


async def test_behind_head_lag_one_then_lagging():
    ctx, db, _ = _ctx([_tbl(2)], [(3, T - 10), (2, T - 100)])
    await sample_all(ctx, NOW)
    r = _stored(db)[1]
    assert (r[5], r[6], r[7]) == (1, 10.0, "fresh")
    later = datetime.fromtimestamp(T + 100, UTC)
    await sample_all(ctx, later)
    r = _stored(db)[1]
    assert (r[5], r[7]) == (1, "lagging")


async def test_missing_served_is_unknown():
    ctx, db, _ = _ctx([_tbl(None), _tbl(77, name="t")], [(3, T - 10), (2, T - 100)])
    await sample_all(ctx, NOW)
    rows = _all(db)
    assert [r[7] for r in rows] == ["unknown", "unknown"]
    assert rows[0][5] is None


async def test_invalid_identifier_is_skipped():
    ctx, db, trino = _ctx([_tbl(1, name="t; drop")], [(1, T)])
    res = await sample_all(ctx, NOW)
    assert res["stored"] == 0 and res["skipped"] == 1
    assert trino.calls == []


async def test_no_registry_service():
    ctx = make_ctx(db=FakeDb(), trino=FakeTrino())
    assert "error" in await sample_all(ctx, NOW)


async def test_history_and_current_api():
    sample = {"pod_id": POD, "schema": "demo", "table": "t", "state": "fresh", "lag_snapshots": 0}
    db = (
        FakeDb()
        .when(r"DISTINCT ON", [sample])
        .when(r"ORDER BY sampled_at ASC", [dict(sample, sampled_at=1), dict(sample, sampled_at=2)])
    )
    async with app_client(["pod_registry", "pod_freshness"], db=db, user="alice") as c:
        r = await c.get("/api/v1/pod_freshness/current", params={"pod_id": POD})
        assert r.status_code == 200 and r.json()["total"] == 1
        r = await c.get("/api/v1/pod_freshness/history", params={"pod_id": POD, "table": "demo.t"})
        assert [i["sampled_at"] for i in r.json()["items"]] == [1, 2]
        args = db.calls(r"ORDER BY sampled_at ASC")[-1][1]
        assert args[:3] == (POD, "demo", "t")
