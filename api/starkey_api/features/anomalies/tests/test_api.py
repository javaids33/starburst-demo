"""HTTP tests against FakeDb."""

from __future__ import annotations

from starkey_api.testing import FakeDb, app_client

A = {"id": 3, "query_id": "q1", "fingerprint": "fp", "user_name": "bob", "direction": "slower", "wall_s": 40.0,
     "baseline_median": 10.0, "ratio": 4.0, "zscore": 30.0, "cause": "queueing", "cause_details": {},
     "severity": "high", "acknowledged_at": None}


def _db() -> FakeDb:
    return (
        FakeDb()
        .when(r"FROM anomalies_anomalies WHERE detected_at", [A])
        .when(r"SELECT count\(\*\)", [{"count": 1}])
        .when(r"FROM anomalies_anomalies WHERE query_id", [A])
        .when(r"FROM anomalies_baselines WHERE fingerprint", [{"fingerprint": "fp", "n": 20, "median_wall": 10.0}])
        .when(r"FROM query_events_completed", [{"query_id": "q1", "wall_s": 40.0}, {"query_id": "q0", "wall_s": 10.0}])
        .when(r"UPDATE anomalies_anomalies", [dict(A, acknowledged_by="bob", acknowledged_at="2026-01-01")])
        .when(r"FROM anomalies_settings", [{"z": 3.5, "min_runs": 10, "min_wall_s": 2.0}])
    )


async def test_list_filters_and_open_only():
    db = _db()
    async with app_client(["anomalies"], db=db, user="bob") as c:
        r = await c.get("/api/v1/anomalies?direction=slower&cause=queueing&user=bob")
        r2 = await c.get("/api/v1/anomalies/")
    assert r.status_code == 200 and r.json()["total"] == 1 and r2.status_code == 200
    sql, args = db.calls(r"FROM anomalies_anomalies WHERE detected_at")[0]
    assert "acknowledged_at IS NULL" in sql and "direction = %s" in sql and "cause = %s" in sql
    assert "slower" in args and "queueing" in args and "bob" in args


async def test_detail_has_baseline_and_runs_oldest_first():
    async with app_client(["anomalies"], db=_db(), user="bob") as c:
        r = await c.get("/api/v1/anomalies/q1")
    body = r.json()
    assert body["baseline"]["n"] == 20 and [x["query_id"] for x in body["runs"]] == ["q0", "q1"]


async def test_detail_404():
    async with app_client(["anomalies"], db=FakeDb(), user="bob") as c:
        assert (await c.get("/api/v1/anomalies/nope")).status_code == 404
        assert (await c.get("/api/v1/anomalies/baselines/nope")).status_code == 404


async def test_ack_records_user():
    db = _db()
    async with app_client(["anomalies"], db=db, user="bob") as c:
        r = await c.post("/api/v1/anomalies/3/ack")
    assert r.status_code == 200 and r.json()["acknowledged_by"] == "bob"
    assert db.calls(r"UPDATE anomalies_anomalies")[0][1][0] == "bob"


async def test_settings_put_requires_admin():
    async with app_client(["anomalies"], db=_db(), user="bob") as c:
        assert (await c.get("/api/v1/anomalies/settings")).json()["z"] == 3.5
        assert (await c.put("/api/v1/anomalies/settings", json={"z": 4})).status_code == 403
    async with app_client(["anomalies"], db=_db(), user="root", admins="root") as c:
        r = await c.put("/api/v1/anomalies/settings", json={"z": 4, "min_runs": 12, "min_wall_s": 1})
        assert r.status_code == 200
        assert (await c.put("/api/v1/anomalies/settings", json={"z": -1})).status_code == 422
