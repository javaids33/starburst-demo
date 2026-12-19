"""Unit tests: FakeTrino + FakeDb + an httpx MockTransport standing in for the pod."""

from __future__ import annotations

import json

import httpx

from starkey_api.features.pod_parity_check.service import (
    PodParityService,
    build_aggregate_sql,
    compare_rows,
    is_numeric_type,
)
from starkey_api.testing.db import FakeDb, app_client, make_ctx
from starkey_api.testing.trino import FakeTrino

POD = "7b1e3c52-9d1a-4f3e-8a57-2c6f0e9d1a11"
TBL = {"pod_id": POD, "pod_name": "p", "endpoint": "http://pod:8090", "schema": "demo", "table": "trips",
       "alias": None, "served_snapshot_id": 111}


class FakeRegistry:
    def __init__(self, tables):
        self.tables = tables

    async def list_tables(self):
        return self.tables


def pod_transport(agg_row, columns=("id", "fare"), calls=None, status=200):
    def handler(req: httpx.Request) -> httpx.Response:
        sql = json.loads(req.content)["sql"]
        if calls is not None:
            calls.append(sql)
        if status != 200:
            return httpx.Response(status, text="boom")
        if "LIMIT 0" in sql:
            return httpx.Response(200, json={"columns": list(columns), "rows": []})
        return httpx.Response(200, json={"columns": [], "rows": [agg_row]})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def make(tables, agg_trino, http, row_filter=None):
    trino = FakeTrino()
    trino.when(r"information_schema\.columns", ["column_name", "data_type"],
               [["id", "bigint"], ["fare", "decimal(10,2)"], ["name", "varchar"]])
    trino.when(r"FOR VERSION AS OF", [], [agg_trino])
    db = FakeDb().when(r"FROM pod_registry_tables", [{"row_filter": row_filter}]).when(
        r"INSERT INTO pod_parity_check_runs", [{"id": 1}])
    ctx = make_ctx(db=db, trino=trino)
    ctx.registry.register("service", "pod_registry", FakeRegistry(tables))
    return ctx, db, trino


AGG = [10, 55, 1, 10, 100, 2, 9]  # count, then sum/min/max for id and fare


def stored(db):
    return db.calls(r"INSERT INTO pod_parity_check_runs")[-1][1]


def test_helpers():
    assert is_numeric_type("decimal(10,2)") and is_numeric_type("BIGINT") and not is_numeric_type("varchar")
    sql = build_aggregate_sql('"t"', ["a"], "a > 1")
    assert sql == 'SELECT count(*), sum("a"), min("a"), max("a") FROM "t" WHERE a > 1'
    assert compare_rows(["a"], [1, 2, 3, 4], [1, 2.0, 3, 4]) == []
    assert compare_rows(["a"], [1, 2, 3, 4], [1, 2, 3, None])[0]["metric"] == "max"


async def test_matching_pod_ok_and_pinned_snapshot():
    calls: list[str] = []
    ctx, db, trino = make([TBL], AGG, pod_transport(AGG, calls=calls), row_filter="region = 'eu'")
    res = await PodParityService(ctx, http=pod_transport(AGG, calls=calls)).run(POD, "demo.trips")
    assert res["ok"] is True and res["diffs"] == [] and res["error"] is None
    assert res["snapshot_id"] == 111
    agg = [c for c in trino.calls if "FOR VERSION AS OF" in c["sql"]][0]["sql"]
    assert "FOR VERSION AS OF 111" in agg and "WHERE region = 'eu'" in agg  # pinned, not head
    assert 'sum("fare")' in agg and "name" not in agg
    assert all(c["source"] == "starkey-pod_parity_check" for c in trino.calls)
    assert any('FROM "trips"' in c for c in calls)
    assert stored(db)[3] is True


async def test_mismatch_lists_diffs():
    bad = [10, 55, 1, 10, 101, 2, 9]
    ctx, db, _ = make([TBL], AGG, None)
    res = await PodParityService(ctx, http=pod_transport(bad)).run(POD, "trips")
    assert res["ok"] is False
    assert res["diffs"] == [{"metric": "sum", "column": "fare", "trino": 100, "pod": 101}]
    assert json.loads(stored(db)[4]) == res["diffs"]


async def test_denied_column_skipped():
    ctx, _, trino = make([TBL], [10, 55, 1, 10], None)
    res = await PodParityService(ctx, http=pod_transport([10, 55, 1, 10], columns=("id",))).run(POD, "trips")
    assert res["ok"] is True
    assert 'fare' not in [c for c in trino.calls if "VERSION" in c["sql"]][0]["sql"]


async def test_unreachable_pod_is_error_row():
    def boom(req):
        raise httpx.ConnectError("refused")

    http = httpx.AsyncClient(transport=httpx.MockTransport(boom))
    ctx, db, _ = make([TBL], AGG, None)
    res = await PodParityService(ctx, http=http).run(POD, "demo.trips")
    assert res["ok"] is False and res["error"]
    assert stored(db)[3] is False and stored(db)[5]


async def test_pod_http_error_and_no_snapshot():
    ctx, _, _ = make([TBL], AGG, None)
    res = await PodParityService(ctx, http=pod_transport(AGG, status=500)).run(POD, "trips")
    assert res["ok"] is False and "500" in res["error"]
    ctx2, _, _ = make([{**TBL, "served_snapshot_id": None}], AGG, None)
    res2 = await PodParityService(ctx2, http=pod_transport(AGG)).run(POD, "trips")
    assert res2["ok"] is False and "snapshot" in res2["error"]


async def test_api_run_and_runs_and_404():
    ctx, db, _ = make([TBL], AGG, None)
    db.when(r"JOIN pod_registry_v", [{**TBL, "endpoint": "http://127.0.0.1:1"}])
    db.when(r"FROM pod_parity_check_runs", [{"id": 1, "pod_id": POD, "table_name": "demo.trips", "snapshot_id": 111,
                                              "ok": True, "diffs": "[]", "error": None, "ran_at": None}])
    async with app_client(["pod_registry", "pod_freshness", "pod_parity_check"], ctx=ctx) as c:
        r = await c.post("/api/v1/pod_parity_check/run", json={"pod_id": "nope", "table": "x"})
        assert r.status_code == 404
        r = await c.post("/api/v1/pod_parity_check/run", json={"pod_id": POD, "table": "trips"})
        assert r.status_code == 200 and r.json()["ok"] is False  # real network refused -> error row, not 500
        r = await c.get("/api/v1/pod_parity_check/runs/")
        assert r.json()["total"] == 1 and r.json()["items"][0]["table"] == "demo.trips"
