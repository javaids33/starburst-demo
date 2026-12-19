from datetime import UTC, datetime

from starkey_api.features.cost_model.worker import process_once
from starkey_api.testing import FakeDb, app_client, make_ctx

PRICING = [
    {
        "id": 1,
        "effective_from": datetime(1970, 1, 1, tzinfo=UTC),
        "model": "vcpu_hour",
        "vcpu_hour_usd": 0.04,
        "node_hour_usd": 0.4,
        "vcpus_per_node": 8,
        "mem_gb_hour_usd": 0.005,
        "scan_tb_usd": 5.0,
        "cluster_nodes": 2,
        "currency": "USD",
    }
]


def _db() -> FakeDb:
    return FakeDb().when(r"FROM cost_model_pricing", PRICING)


async def test_pricing_put_requires_admin():
    async with app_client(["cost_model"], db=_db(), user="bob", admins="alice") as c:
        r = await c.put("/api/v1/cost_model/pricing", json={"vcpu_hour_usd": 1})
        assert r.status_code == 403


async def test_pricing_put_rejects_negatives_and_inserts():
    db = _db().when(r"INSERT INTO cost_model_pricing", [{"id": 2}])
    async with app_client(["cost_model"], db=db, user="alice", admins="alice") as c:
        assert (await c.put("/api/v1/cost_model/pricing", json={"vcpu_hour_usd": -1})).status_code == 422
        assert (await c.put("/api/v1/cost_model/pricing", json={"scan_tb_usd": -0.1})).status_code == 422
        assert (await c.put("/api/v1/cost_model/pricing", json={"model": "bogus"})).status_code == 422
        assert (await c.put("/api/v1/cost_model/pricing", json={"vcpu_hour_usd": 0.1})).status_code == 200
    assert len(db.calls("INSERT INTO cost_model_pricing")) == 1


async def test_get_pricing_both_paths():
    async with app_client(["cost_model"], db=_db()) as c:
        for p in ("/api/v1/cost_model/pricing", "/api/v1/cost_model"):
            assert (await c.get(p)).status_code == 200
        assert (await c.get("/api/v1/cost_model/pricing")).json()["current"]["id"] == 1


async def test_summary_unallocated_never_negative():
    rows = [
        {
            "key": "u1",
            "queries": 2,
            "cost_total_usd": 1000.0,
            "cost_cpu_usd": 1000.0,
            "cost_mem_usd": 0,
            "cost_scan_usd": 0,
        }
    ]
    db = _db().when(r"FROM cost_model_query q", rows)
    async with app_client(["cost_model"], db=db) as c:
        j = (await c.get("/api/v1/cost_model/summary?since=1h")).json()
    assert j["allocated"] == 1000.0 and j["unallocated"] == 0.0 and j["avg_cost"] == 500.0


async def test_summary_bad_params():
    async with app_client(["cost_model"], db=_db()) as c:
        assert (await c.get("/api/v1/cost_model/summary?group_by=nope")).status_code == 422
        assert (await c.get("/api/v1/cost_model/summary?since=zzz")).status_code == 422
        assert (await c.get("/api/v1/cost_model/queries/top?by=nope")).status_code == 422


async def test_recompute_admin_only():
    async with app_client(["cost_model"], db=_db(), user="bob", admins="alice") as c:
        assert (await c.post("/api/v1/cost_model/recompute")).status_code == 403


async def test_worker_consumes_batch_and_upserts():
    ev = {
        "query_id": "q1",
        "completed_seq": 5,
        "end_time": datetime(2026, 1, 1, tzinfo=UTC),
        "user_name": "u",
        "cpu_s": 3600.0,
        "wall_s": 10.0,
        "catalogs": ["iceberg"],
    }
    db = _db().when(r"FROM query_events_completed", [ev]).when(r"core_watermarks", [])
    ctx = make_ctx(db=db)
    assert await process_once(ctx) == 1
    ((_, args),) = db.calls("INSERT INTO cost_model_query")
    assert args[0] == "q1" and args[10] == 0.04 and args[11] == 1
    assert db.calls("INSERT INTO core_watermarks")


async def test_service_registered_and_cost_for():
    ev = {"query_id": "q9", "end_time": datetime(2026, 1, 1, tzinfo=UTC), "cpu_s": 3600.0, "wall_s": 1.0}
    db = _db().when(r"FROM query_events WHERE", [ev])
    async with app_client(["cost_model"], db=db) as c:
        svc = c.ctx.registry.get("service", "cost_model")
        out = await svc.cost_for("q9")
        assert out["cost_total_usd"] == 0.04


async def test_cost_for_missing():
    async with app_client(["cost_model"], db=_db()) as c:
        assert await c.ctx.registry.get("service", "cost_model").cost_for("nope") is None


async def test_query_cost_endpoint():
    ev = {"query_id": "q9", "end_time": datetime(2026, 1, 1, tzinfo=UTC), "cpu_s": 3600.0, "wall_s": 1.0}
    async with app_client(["cost_model"], db=_db().when(r"FROM query_events WHERE", [ev])) as c:
        assert (await c.get("/api/v1/cost_model/queries/q9")).json()["cost_total_usd"] == 0.04
    async with app_client(["cost_model"], db=_db()) as c:
        assert (await c.get("/api/v1/cost_model/queries/zz")).status_code == 404
