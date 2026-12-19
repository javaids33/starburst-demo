from __future__ import annotations

from starkey_api.testing import FakeDb, app_client


async def test_api_routes_and_admin_guard():
    db = FakeDb().when(r"FROM freshness_sla_slas ORDER", [{"id": 1, "fqn": "a.b.c", "kind": "max_age"}]).when(
        r"freshness_sla_status_v", []).when(r"freshness_sla_breaches", [])
    async with app_client(["freshness", "incidents", "freshness_sla"], db=db, user="admin", run_migrations=False) as c:
        for p in ("/slas", "/slas/", "/status", "/breaches"):
            r = await c.get("/api/v1/freshness_sla" + p)
            assert r.status_code == 200, (p, r.text)
            assert "items" in r.json() and "total" in r.json()
        r = await c.post("/api/v1/freshness_sla/slas", json={"fqn": "bad", "kind": "max_age", "max_age_minutes": 1})
        assert r.status_code == 422
        r = await c.post("/api/v1/freshness_sla/slas", json={"fqn": "a.b.c", "kind": "daily_by"})
        assert r.status_code == 422
        assert c.ctx.registry.service("freshness_sla") is not None
        assert c.ctx.registry.get("bundle_provider", "freshness_sla").order == 66
    feats = ["freshness", "incidents", "freshness_sla"]
    async with app_client(feats, db=FakeDb(), user="bob", run_migrations=False) as c:
        body = {"fqn": "a.b.c", "kind": "max_age", "max_age_minutes": 1}
        assert (await c.post("/api/v1/freshness_sla/slas", json=body)).status_code == 403
        assert (await c.delete("/api/v1/freshness_sla/slas/1")).status_code == 403
        assert (await c.post("/api/v1/freshness_sla/slas/1/evaluate")).status_code == 403
        assert (await c.get("/api/v1/freshness_sla/status")).status_code == 200
