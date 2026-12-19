"""End-to-end against real Postgres (needs STARKEY_TEST_DATABASE_URL; skipped otherwise)."""

import importlib
from datetime import UTC, datetime, timedelta

import pytest

from starkey_api.features.chargeback.worker import process_once
from starkey_api.features.cost_model.router import summary
from starkey_api.features.cost_model.store import upsert_events
from starkey_api.features.teams.service import TeamsService
from starkey_api.testing import make_ctx

R = importlib.import_module("starkey_api.features.chargeback.router")

pytestmark = pytest.mark.pg_features("cost_model", "teams", "chargeback")

NOW = datetime.now(UTC)
PERIOD = NOW.strftime("%Y-%m")


async def _ins(db, qid, user, cpu_s, seq, tags=(), client_info=None, source="cli", end=None):
    await db.execute(
        "INSERT INTO query_events (query_id, user_name, end_time, cpu_s, wall_s, physical_input_bytes, completed_seq, "
        "catalogs, source, client_tags, client_info) VALUES (%s,%s,%s,%s,10,0,%s,%s,%s,%s,%s)",
        qid, user, end or NOW, cpu_s, seq, ["iceberg"], source, list(tags), client_info,
    )  # fmt: skip


async def _setup(pg_db):
    ctx = make_ctx(db=pg_db, admins="admin")
    svc = TeamsService(ctx)
    ctx.registry.register("service", "teams", svc)
    fin = await svc.create_team("finance")
    await svc.create_team("etl")
    await svc.update_team(fin["id"], {"monthly_budget_usd": 0.05})
    await svc.create_mapping("etl", "client_info_group", "etl", 10)
    await _ins(pg_db, "a", "alice", 3600, 1, tags=["team:finance"])  # 0.04
    await _ins(pg_db, "b", "bob", 3600, 2, client_info='{"group": "etl"}')  # 0.04
    await _ins(pg_db, "c", "carol", 1800, 3)  # unmapped 0.02
    await process_once(ctx)
    ev = await pg_db.fetch("SELECT * FROM query_events")
    await upsert_events(pg_db, ev)
    return ctx


async def test_report_totals_attribution_budget_snapshot(pg_db):
    ctx = await _setup(pg_db)
    teams = {r["query_id"]: r["team"] for r in await pg_db.fetch("SELECT * FROM chargeback_query_team")}
    assert teams == {"a": "finance", "b": "etl", "c": "Unassigned"}

    rep = await R.make_report(ctx, PERIOD, "team", allocate_idle=False)
    cm = await summary("40d", "user", ctx)
    assert rep["totals"]["allocated"] == pytest.approx(cm["allocated"])
    rows = {r["key"]: r for r in rep["rows"]}
    assert rows["finance"]["cost_usd"] == pytest.approx(0.04) and rows["finance"]["budget_used_pct"] == pytest.approx(
        80
    )
    assert "Unassigned" in rows
    on = await R.make_report(ctx, PERIOD, "team", allocate_idle=True)
    assert sum(r["cost_usd"] for r in on["rows"]) == pytest.approx(on["totals"]["cluster"])

    alerts = await pg_db.fetch("SELECT * FROM chargeback_budget_alerts")
    assert [a["team"] for a in alerts] == ["finance"] and alerts[0]["pct"] >= 80
    assert await pg_db.fetchval("SELECT sum(cost_usd) FROM chargeback_team_daily") == pytest.approx(0.1)

    snap = await R.create_snapshot(R.SnapshotBody(period=PERIOD), ctx)
    await pg_db.execute(
        "INSERT INTO cost_model_pricing (effective_from, vcpu_hour_usd) VALUES (now() - interval '1 hour', 1.0)"
    )
    await R.reresolve("30d", ctx, "admin")
    from starkey_api.features.cost_model.router import recompute

    await recompute("30d", ctx, "admin")
    again = await R.get_snapshot(snap["id"], ctx)
    assert again["payload"]["rows"] == snap["payload"]["rows"]
    assert (await R.make_report(ctx, PERIOD, "team", False))["totals"]["allocated"] > 1.0
    with pytest.raises(Exception, match="immutable"):
        await pg_db.execute("UPDATE chargeback_snapshots SET period = '2000-01'")


async def test_group_by_and_drill(pg_db):
    ctx = await _setup(pg_db)
    rep = await R.make_report(ctx, PERIOD, "team,user", allocate_idle=False)
    assert "finance / alice" in {r["key"] for r in rep["rows"]}
    d = await R.team_drill("finance", PERIOD, ctx)
    assert d["by_user"][0]["key"] == "alice" and d["cost_usd"] == pytest.approx(0.04)
    wl = await R.make_report(ctx, PERIOD, "team,workload_type", allocate_idle=False)
    assert any(r["sub"] == "unknown" for r in wl["rows"])
    old = NOW - timedelta(days=400)
    await _ins(pg_db, "z", "zed", 10, 9, end=old)
    assert (await R.make_report(ctx, old.strftime("%Y-%m"), "team", False))["rows"] is not None
