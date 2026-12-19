"""Formula + aggregation tests against real Postgres (skipped without CONSOLE_TEST_DATABASE_URL)."""

from datetime import UTC, datetime, timedelta

import pytest

from console_api.features.cost_model.router import recompute, summary, top_queries
from console_api.features.cost_model.store import load_pricing, upsert_events
from console_api.testing import make_ctx

pytestmark = pytest.mark.pg_features("cost_model")

NOW = datetime.now(UTC)


async def _ins(db, qid, user, end, cpu_s, seq, internal=False, scan=0):
    await db.execute(
        "INSERT INTO query_events (query_id, user_name, end_time, cpu_s, wall_s, physical_input_bytes, completed_seq, "
        "internal, catalogs, source) VALUES (%s,%s,%s,%s,10,%s,%s,%s,%s,'cli')",
        qid,
        user,
        end,
        cpu_s,
        scan,
        seq,
        internal,
        ["iceberg"],
    )


async def test_seed_and_formulas(pg_db):
    pricing = await load_pricing(pg_db)
    assert len(pricing) == 1 and pricing[0]["vcpu_hour_usd"] == 0.04
    await _ins(pg_db, "a", "u1", NOW - timedelta(hours=1), 3600, 1)
    ev = await pg_db.fetch("SELECT * FROM query_events WHERE query_id='a'")
    await upsert_events(pg_db, ev)
    row = await pg_db.fetchrow("SELECT * FROM cost_model_query_v WHERE query_id='a'")
    assert abs(row["cost_cpu_usd"] - 0.04) < 1e-12


async def test_effective_from_respected(pg_db):
    await pg_db.execute(
        "INSERT INTO cost_model_pricing (effective_from, vcpu_hour_usd) VALUES (%s, 0.08)", NOW - timedelta(days=1)
    )
    await _ins(pg_db, "old", "u1", NOW - timedelta(days=3), 3600, 1)
    await _ins(pg_db, "new", "u1", NOW - timedelta(hours=1), 3600, 2)
    ctx = make_ctx(db=pg_db)
    await recompute("30d", ctx, "admin")
    costs = {r["query_id"]: r["cost_cpu_usd"] for r in await pg_db.fetch("SELECT * FROM cost_model_query")}
    assert abs(costs["old"] - 0.04) < 1e-12 and abs(costs["new"] - 0.08) < 1e-12


async def test_summary_sums_equal_unallocated_nonneg_recompute_idempotent(pg_db):
    for i, (u, d) in enumerate([("u1", 0), ("u2", 1), ("u1", 2)]):
        await _ins(pg_db, f"q{i}", u, NOW - timedelta(days=d, minutes=5), 1800 * (i + 1), i + 1)
    await _ins(pg_db, "int", "console", NOW, 99999, 10, internal=True)
    ctx = make_ctx(db=pg_db)
    await recompute("30d", ctx, "admin")
    snap1 = await pg_db.fetch("SELECT query_id, cost_total_usd FROM cost_model_query ORDER BY 1")
    await recompute("30d", ctx, "admin")
    assert snap1 == await pg_db.fetch("SELECT query_id, cost_total_usd FROM cost_model_query ORDER BY 1")
    assert [r["query_id"] for r in snap1] == ["q0", "q1", "q2"]  # internal excluded
    by_user = await summary("30d", "user", ctx)
    by_day = await summary("30d", "day", ctx)
    by_cat = await summary("30d", "catalog", ctx)
    assert abs(by_user["allocated"] - by_day["allocated"]) < 1e-12
    assert abs(by_user["allocated"] - by_cat["allocated"]) < 1e-12
    assert by_user["unallocated"] >= 0 and by_user["cluster_cost"] > 0
    assert (await summary("30d", "workload_type", ctx))["rows"][0]["key"] == "unknown"
    top = await top_queries("cpu", "30d", None, 2, ctx)
    assert [r["query_id"] for r in top["items"]] == ["q2", "q1"]
