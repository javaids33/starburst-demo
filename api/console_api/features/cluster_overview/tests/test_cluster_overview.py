"""cluster_overview unit tests (fake Trino and fake DB) plus a retention test on real Postgres when available."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from console_api.core.trino import TrinoError
from console_api.features.cluster_overview import service
from console_api.features.cluster_overview.service import (
    collect_sample,
    parse_trino_duration,
    prune,
    store_sample,
    valid_query_id,
)
from console_api.features.cluster_overview.worker import sample_once
from console_api.testing.db import FakeDb, app_client, make_ctx
from console_api.testing.trino import FakeTrino

QID = "20261218_120000_00001_abcde"


class StatusTrino(FakeTrino):
    """FakeTrino that also answers the REST endpoints the sampler and summary use."""

    def __init__(self, *, rest: dict | None = None, rest_error: Exception | None = None) -> None:
        super().__init__()
        self.rest_map = (
            rest
            if rest is not None
            else {
                "/v1/info": {
                    "nodeVersion": {"version": "484"},
                    "environment": "console_dev",
                    "coordinator": True,
                    "starting": False,
                    "uptime": "10.65m",
                },
                "/v1/status": {
                    "heapUsed": 1_000_000,
                    "heapAvailable": 3_000_000,
                    "processCpuLoad": 0.25,
                    "processors": 12,
                },
            }
        )
        self.rest_error = rest_error

    async def rest_get(self, path: str, user: str | None = None):
        if self.rest_error is not None:
            raise self.rest_error
        return self.rest_map[path]


def _healthy_trino() -> StatusTrino:
    t = StatusTrino()
    t.when(r"GROUP BY 1", ["state", "n"], [["RUNNING", 3], ["QUEUED", 2], ["BLOCKED", 1], ["FINISHED", 99]])
    t.when(r"state = 'active'", ["_col0"], [[1]])
    t.when(r"jmx\.current", ["failed", "completed"], [[0.08, 16.05]])
    return t


# ---------------------------------------------------------------- pure helpers


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("10.65m", 639.0), ("500.00ms", 0.5), ("1.00d", 86400.0), ("45.00s", 45.0), ("2.5h", 9000.0)],
)
def test_parse_trino_duration(text, seconds):
    assert parse_trino_duration(text) == pytest.approx(seconds)


def test_parse_trino_duration_rejects_garbage():
    assert parse_trino_duration("soon") is None
    assert parse_trino_duration(None) is None


@pytest.mark.parametrize(
    ("qid", "ok"),
    [(QID, True), ("a;b", False), ('a"b', False), ("", False), ("x y", False), ("x'--", False)],
)
def test_valid_query_id(qid, ok):
    assert valid_query_id(qid) is ok


# ---------------------------------------------------------------- sampling


async def test_collect_sample_maps_trino_sources():
    sample = await collect_sample(_healthy_trino(), datetime(2026, 12, 18, tzinfo=UTC))
    assert sample["up"] is True
    assert sample["active_nodes"] == 1
    assert sample["running"] == 3
    assert sample["queued"] == 2
    assert sample["blocked"] == 1
    assert sample["failed_1m"] == 0
    assert sample["finished_1m"] == 16
    assert sample["heap_used_bytes"] == 1_000_000
    assert sample["heap_max_bytes"] == 3_000_000
    assert sample["cpu_load"] == pytest.approx(0.25)


async def test_collect_sample_failure_marks_down():
    sample = await collect_sample(StatusTrino(rest_error=ConnectionError("refused")))
    assert sample["up"] is False
    assert sample["active_nodes"] == 0
    assert sample["running"] is None


async def test_collect_sample_sql_error_marks_down():
    t = _healthy_trino()
    t.when(r"GROUP BY 1", error=TrinoError("boom", "GENERIC_INTERNAL_ERROR", "INTERNAL_ERROR"))
    sample = await collect_sample(t)
    assert sample["up"] is False


async def test_collect_sample_without_trino_is_down():
    sample = await collect_sample(None)
    assert sample["up"] is False and sample["active_nodes"] == 0


async def test_sample_once_stores_row():
    db = FakeDb().when(r"INSERT INTO cluster_overview_samples", rowcount=1)
    ctx = make_ctx(db=db, trino=_healthy_trino())
    sample = await sample_once(ctx, datetime(2026, 12, 18, 12, 0, tzinfo=UTC))
    assert sample["up"] is True
    sql, args = db.calls(r"INSERT INTO cluster_overview_samples")[0]
    assert "ON CONFLICT (ts) DO NOTHING" in sql
    assert len(args) == len(service.SAMPLE_COLUMNS)
    assert args[0] == datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


async def test_retention_prune_uses_seven_days():
    db = FakeDb().when(r"DELETE FROM cluster_overview_samples", rowcount=5)
    assert await prune(db) == 5
    sql, args = db.calls(r"DELETE FROM cluster_overview_samples")[0]
    assert "make_interval(days" in sql
    assert args == (service.RETENTION_DAYS,) == (7,)


async def test_store_sample_fields_in_column_order():
    db = FakeDb().when(r"INSERT", rowcount=1)
    await store_sample(db, {c: None for c in service.SAMPLE_COLUMNS} | {"up": False, "ts": "t"})
    _, args = db.calls(r"INSERT")[0]
    assert args[0] == "t" and args[-1] is False


@pytest.mark.pg_features("cluster_overview")
async def test_retention_removes_only_old_samples(pg_db):
    now = datetime.now(UTC)
    old = now - timedelta(days=8)
    recent = now - timedelta(days=6)
    for ts in (old, recent):
        await pg_db.execute("INSERT INTO cluster_overview_samples (ts, up) VALUES (%s, true)", ts)
    removed = await prune(pg_db, 7)
    assert removed == 1
    rows = await pg_db.fetch("SELECT ts FROM cluster_overview_samples")
    assert [r["ts"] for r in rows] == [recent]


# ---------------------------------------------------------------- HTTP API


async def test_summary_reports_version_and_nodes():
    t = _healthy_trino()
    t.when(
        r"system\.runtime\.nodes",
        ["node_id", "http_uri", "node_version", "coordinator", "state"],
        [["n1", "http://x:8080", "484", True, "active"]],
    )
    async with app_client(["cluster_overview"], user="alice", trino=t) as c:
        r = await c.get("/api/v1/cluster_overview/summary")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == "484"
    assert body["uptime"] == pytest.approx(639.0)
    assert body["coordinator"] is True
    assert body["active_nodes"] == 1
    assert body["running"] == 3 and body["queued"] == 2
    assert body["nodes"][0]["node_id"] == "n1"


async def test_summary_503_when_trino_down():
    async with app_client(["cluster_overview"], user="alice", trino=StatusTrino(rest_error=OSError("down"))) as c:
        r = await c.get("/api/v1/cluster_overview/summary")
    assert r.status_code == 503


async def test_history_defaults_and_bounds():
    db = FakeDb().when(r"FROM cluster_overview_samples", rows=[{"ts": "t1", "up": True}])
    async with app_client(["cluster_overview"], user="alice", db=db) as c:
        ok = await c.get("/api/v1/cluster_overview/history")
        bad = await c.get("/api/v1/cluster_overview/history?minutes=0")
        too_big = await c.get("/api/v1/cluster_overview/history?minutes=99999")
    assert ok.status_code == 200
    assert ok.json()["minutes"] == 60 and ok.json()["total"] == 1
    assert db.calls(r"make_interval\(mins")[-1][1] == (60,)
    assert bad.status_code == 422 and too_big.status_code == 422


async def test_live_queries_lists_and_excludes_internal():
    t = _healthy_trino()
    t.when(
        r"FROM system\.runtime\.queries\s+WHERE state IN",
        [
            "query_id",
            "state",
            "user",
            "source",
            "query",
            "resource_group_id",
            "queued_time_ms",
            "analysis_time_ms",
            "planning_time_ms",
            "created",
            "started",
        ],
        [[QID, "RUNNING", "alice", "console-ui", "SELECT 1", ["global"], 0, 1, 2, "c", "s"]],
    )
    async with app_client(["cluster_overview"], user="alice", trino=t) as c:
        r = await c.get("/api/v1/cluster_overview/queries/live")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1 and body["items"][0]["query_id"] == QID
    sql = next(call["sql"] for call in t.calls if "system.runtime.queries" in call["sql"] and "IN (" in call["sql"])
    assert "console-internal" in sql
    call = next(c for c in t.calls if "IN (" in c["sql"])
    assert call["user"] == "alice" and call["source"] == "console-cluster_overview"


async def test_kill_requires_admin():
    t = _healthy_trino()
    async with app_client(["cluster_overview"], user="alice", trino=t) as c:
        r = await c.post(f"/api/v1/cluster_overview/queries/{QID}/kill")
    assert r.status_code == 403
    assert not any("kill_query" in call["sql"] for call in t.calls)


async def test_kill_rejects_bad_id_for_admin():
    t = _healthy_trino()
    async with app_client(["cluster_overview"], user="admin", trino=t) as c:
        r = await c.post("/api/v1/cluster_overview/queries/bad%3Bid/kill")
    assert r.status_code == 400
    assert not any("kill_query" in call["sql"] for call in t.calls)


async def test_kill_calls_trino_for_admin():
    t = _healthy_trino()
    t.when(r"CALL system\.runtime\.kill_query", [], [])
    async with app_client(["cluster_overview"], user="admin", trino=t) as c:
        r = await c.post(f"/api/v1/cluster_overview/queries/{QID}/kill")
    assert r.status_code == 200, r.text
    assert r.json() == {"query_id": QID, "killed": True}
    call = next(c for c in t.calls if "kill_query" in c["sql"])
    assert f"query_id => '{QID}'" in call["sql"]
    assert "message => 'killed from Trino Console'" in call["sql"]


async def test_kill_unknown_query_is_404():
    t = _healthy_trino()
    t.when(r"CALL system\.runtime\.kill_query", error="Target query not found: " + QID)
    async with app_client(["cluster_overview"], user="admin", trino=t) as c:
        r = await c.post(f"/api/v1/cluster_overview/queries/{QID}/kill")
    assert r.status_code == 404


async def test_latest_sample_service_registered():
    db = FakeDb().when(r"ORDER BY ts DESC LIMIT 1", rows=[{"ts": "t", "up": True, "running": 0}])
    async with app_client(["cluster_overview"], user="alice", db=db) as c:
        svc = c.ctx.registry.get("service", "cluster_overview")
    assert svc is not None
    assert await svc.latest_sample() == {"ts": "t", "up": True, "running": 0}


async def test_latest_sample_none_when_empty():
    db = FakeDb()
    svc = service.ClusterOverviewService(db)
    assert await svc.latest_sample() is None


def test_feature_descriptor():
    from console_api.features import cluster_overview

    assert cluster_overview.FEATURE.id == "cluster_overview"
    assert cluster_overview.FEATURE.router is not None
    assert cluster_overview.FEATURE.workers
