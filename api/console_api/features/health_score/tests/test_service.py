"""Service + API on real Postgres (fixtures from the usage GOLDEN contract)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from console_api.features.health_score.service import HealthScoreService
from console_api.features.usage.contract import GOLDEN
from console_api.testing import FakeDb, app_client, make_ctx

pytestmark = pytest.mark.pg_features(
    "freshness", "incidents", "freshness_sla", "quality_checks", "usage", "health_score"
)
NOW = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
ORDERS, CUSTOMERS, EMPTY = "iceberg.sales.orders", "iceberg.sales.customers", "iceberg.sales.empty"


async def seed(db):
    for days, fqn, user, q, b, r, f in GOLDEN["table_daily"]:
        await db.execute(
            "INSERT INTO usage_table_daily (day, fqn, user_name, queries, bytes_read, rows_read, failed) "
            "VALUES (current_date - %s, %s, %s, %s, %s, %s, %s)", days, fqn, user, q, b, r, f)
    await db.execute("INSERT INTO freshness_sla_slas (fqn, kind, max_age_minutes) VALUES (%s, 'max_age', 60)", ORDERS)
    await db.execute("INSERT INTO freshness_sla_status (fqn, state) VALUES (%s, 'ok')", ORDERS)
    await db.execute(
        "INSERT INTO quality_checks_checks (fqn, name, kind, sql) VALUES (%s, 'c', 'non_empty', 'select 1')", ORDERS)
    await db.execute(
        "INSERT INTO quality_checks_runs (check_id, run_id, status) "
        "SELECT id, gen_random_uuid(), 'pass' FROM quality_checks_checks")
    await db.execute("INSERT INTO usage_products (name) VALUES ('sales')")
    await db.execute(
        "INSERT INTO usage_product_members (product_id, fqn) SELECT id, f FROM usage_products, "
        "unnest(%s::text[]) f", [ORDERS, CUSTOMERS, EMPTY])


async def test_compute_get_history_leaderboard_product(pg_db):
    await seed(pg_db)
    ctx = make_ctx(db=pg_db)
    svc = HealthScoreService(ctx, clock=lambda: NOW)
    assert await svc.compute_all(NOW - timedelta(hours=1)) == 3
    assert await svc.compute_all(NOW) == 3
    good = await svc.get(ORDERS)
    assert good["score"] >= 95 and good["flags"] == []
    cust = await svc.get(CUSTOMERS)
    assert set(cust["flags"]) == {"no_sla", "no_checks"}
    assert [h["computed_at"] for h in await svc.history(ORDERS)] == [NOW - timedelta(hours=1), NOW]
    worst = await svc.leaderboard(worst=True, limit=1)
    assert worst[0]["fqn"] != ORDERS
    # product: weighted by queries_30d (orders 3, customers 1, empty 0)
    prod = await svc.product(1)
    exp = (good["score"] * 3 + cust["score"] * 1) / 4
    assert prod["score"] == pytest.approx(exp, abs=0.01) and prod["members"] == 3
    assert prod["worst"]["score"] == min(good["score"], cust["score"], (await svc.get(EMPTY))["score"])


async def test_breach_and_incident_and_failed_writes(pg_db):
    await seed(pg_db)
    svc = HealthScoreService(make_ctx(db=pg_db), clock=lambda: NOW)
    await svc.compute_all(NOW)
    base = (await svc.get(ORDERS))["score"]
    await pg_db.execute("UPDATE freshness_sla_status SET state = 'breached' WHERE fqn = %s", ORDERS)
    await pg_db.execute(
        "INSERT INTO incidents_incidents (fqn, kind, title, dedup_key) VALUES (%s, 'sla_breach', 't', 'sla:x')", ORDERS)
    await pg_db.execute(
        "INSERT INTO query_events (query_id, state, output_table, end_time) VALUES "
        "('q1', 'FINISHED', %s, now()), ('q2', 'FAILED', %s, now()), "
        "('q3', 'FAILED', %s, now() - interval '30 days')", ORDERS, ORDERS, ORDERS)
    await svc.compute_all(NOW + timedelta(minutes=5))
    s = await svc.get(ORDERS)
    assert base - s["score"] >= 40
    assert s["reliability_score"] == 30  # 1 of 2 failed -> 50, -20 incident; the 30d-old failure is ignored
    assert {"open_incident", "write_failures"} <= set(s["flags"])


async def test_weight_change_reflected(pg_db):
    await seed(pg_db)
    await pg_db.execute("UPDATE freshness_sla_status SET state = 'breached'")
    svc = HealthScoreService(make_ctx(db=pg_db), clock=lambda: NOW)
    await svc.compute_all(NOW)
    before = (await svc.get(ORDERS))["score"]
    w = await svc.set_weights({"freshness": 0.0, "quality": 1.0, "reliability": 0.0})
    assert w["freshness"] == 0 and w["quality"] == 1
    after = (await svc.get(ORDERS))["score"]
    assert after > before


async def test_api_routes_and_admin_guard():
    db = FakeDb().when(r"FROM health_score_latest WHERE fqn", [
        {"fqn": "a.b.c", "score": 90.0, "flags": ["no_sla"], "details": {}}]).when(
        r"health_score_settings WHERE", [{"value": {"freshness": 0.4, "quality": 0.4, "reliability": 0.2}}])
    feats = ["freshness", "incidents", "freshness_sla", "quality_checks", "usage", "health_score"]
    async with app_client(feats, db=db, user="admin", run_migrations=False) as c:
        r = await c.get("/api/v1/health_score/tables/a.b.c")
        assert r.status_code == 200 and r.json()["score"] == 90
        assert (await c.get("/api/v1/health_score/tables/x.y.z/history")).json()["total"] == 0
        for p in ("/leaderboard", "/leaderboard/", "/settings", "/settings/"):
            assert (await c.get("/api/v1/health_score" + p, params={"worst": "true"})).status_code == 200
        assert (await c.get("/api/v1/health_score/products/9")).status_code == 404
        assert (await c.put("/api/v1/health_score/settings", json={"quality": -1})).status_code == 422
        assert c.ctx.registry.service("health_score") is not None
    async with app_client(feats, db=FakeDb(), user="bob", run_migrations=False) as c:
        assert (await c.put("/api/v1/health_score/settings", json={"quality": 1})).status_code == 403


async def test_leaderboard_search_and_targeted_recompute(pg_db):
    await seed(pg_db)
    svc = HealthScoreService(make_ctx(db=pg_db), clock=lambda: NOW)
    await svc.compute_all(NOW)
    assert [r["fqn"] for r in await svc.leaderboard(True, 50, "sales.ord")] == [ORDERS]
    assert await svc.leaderboard(True, 50, "no_such_%") == []
    assert len(await svc.leaderboard(True, 50, "")) == 3
    # an open incident + targeted recompute only touches that table
    await pg_db.execute(
        "INSERT INTO incidents_incidents (fqn, kind, severity, title, dedup_key) VALUES (%s,'x','warning','t','k')",
        ORDERS)
    later = NOW + timedelta(minutes=1)
    assert await svc.compute_all(later, only={ORDERS}) == 1
    assert "open_incident" in (await svc.get(ORDERS))["flags"]
    assert (await svc.get(CUSTOMERS))["computed_at"] == NOW
