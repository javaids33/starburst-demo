"""Postgres tests: worker end to end on seeded query_events (needs CONSOLE_TEST_DATABASE_URL)."""

from __future__ import annotations

import os
import random
from datetime import UTC, datetime, timedelta

import pytest

from console_api.features.anomalies.router import _list as list_anoms
from console_api.features.anomalies.router import ack, detail
from console_api.features.anomalies.worker import detect_once
from console_api.testing import make_ctx

pytestmark = [
    pytest.mark.skipif(not os.environ.get("CONSOLE_TEST_DATABASE_URL"), reason="CONSOLE_TEST_DATABASE_URL not set"),
    pytest.mark.pg_features("anomalies"),
]

_seq = [0]


async def ev(db, qid, fp, wall, *, seq=None, internal=False, state="FINISHED", ops=None, **kw):
    _seq[0] += 1
    cols = dict(queued_s=0.1, planning_s=0.2, cpu_s=wall * 0.8, physical_input_bytes=1_000_000, plan_hash="p1",
                resource_group="global")
    cols.update(kw)
    await db.execute(
        "INSERT INTO query_events (query_id, fingerprint, user_name, state, internal, query_type, wall_s, queued_s, "
        "planning_s, cpu_s, physical_input_bytes, plan_hash, resource_group, end_time, completed_seq) "
        "VALUES (%s,%s,'alice',%s,%s,'SELECT',%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        qid, fp, state, internal, wall, cols["queued_s"], cols["planning_s"], cols["cpu_s"],
        cols["physical_input_bytes"], cols["plan_hash"], cols["resource_group"],
        datetime.now(UTC) - timedelta(minutes=1), seq or _seq[0],
    )
    if ops:
        await db.execute("INSERT INTO query_event_plans (query_id, operator_summaries) VALUES (%s, %s)", qid,
                         __import__("psycopg").types.json.Jsonb(ops))


async def seed_normal(db, fp, n=20):
    rnd = random.Random(7)
    for i in range(n):
        await ev(db, f"{fp}-n{i}", fp, 10 + rnd.uniform(-0.4, 0.4))


async def test_slow_flagged_normal_not_and_ack(pg_db):
    ctx = make_ctx(db=pg_db, trino=None)
    await seed_normal(pg_db, "fp1")
    await ev(pg_db, "fp1-slow", "fp1", 40.0)
    await ev(pg_db, "fp1-ok", "fp1", 10.5)
    await detect_once(ctx)
    rows = await pg_db.fetch("SELECT * FROM anomalies_anomalies")
    assert [r["query_id"] for r in rows] == ["fp1-slow"]
    r = rows[0]
    assert r["direction"] == "slower" and 3.7 < r["ratio"] < 4.3 and r["cause"] == "unknown"
    assert (await pg_db.fetchrow("SELECT n FROM anomalies_baselines WHERE fingerprint='fp1'"))["n"] == 22
    # idempotent replay
    await pg_db.execute("DELETE FROM core_watermarks WHERE consumer = 'anomalies'")
    await detect_once(ctx)
    assert await pg_db.fetchval("SELECT count(*) FROM anomalies_anomalies") == 1
    # detail + ack removes from open
    d = await detail("fp1-slow", ctx=ctx)
    assert d["baseline"]["n"] >= 20 and d["runs"][-1]["query_id"] in ("fp1-ok", "fp1-slow")
    assert (await list_anoms(limit=200, offset=0, ctx=ctx))["total"] == 1
    await ack(r["id"], ctx=ctx, user="bob")
    assert (await list_anoms(limit=200, offset=0, ctx=ctx))["total"] == 0
    assert (await list_anoms(status="all", limit=200, offset=0, ctx=ctx))["total"] == 1
    assert await pg_db.fetchval("SELECT count(*) FROM anomalies_open") == 0


async def test_under_min_runs_never_flagged_and_internal_ignored(pg_db):
    ctx = make_ctx(db=pg_db, trino=None)
    await seed_normal(pg_db, "fp2", n=9)
    await ev(pg_db, "fp2-slow", "fp2", 90.0)
    for i in range(15):
        await ev(pg_db, f"fp3-i{i}", "fp3", 10.0, internal=True)
    await ev(pg_db, "fp3-slow", "fp3", 90.0, internal=True)
    await detect_once(ctx)
    assert await pg_db.fetchval("SELECT count(*) FROM anomalies_anomalies") == 0


async def test_causes_end_to_end_and_incident(pg_db):
    ctx = make_ctx(db=pg_db, trino=None)
    opened = []

    class Inc:
        async def open(self, **kw):
            opened.append(kw)

    ctx.registry.register("service", "incidents", Inc())
    for fp in ("q", "p", "g", "l"):
        await seed_normal(pg_db, fp)
    await ev(pg_db, "q-slow", "q", 40.0, queued_s=25.0, cpu_s=5.0)
    await ev(pg_db, "p-slow", "p", 40.0, plan_hash="p2")
    await ev(pg_db, "g-slow", "g", 40.0, physical_input_bytes=2_000_000)
    await ev(pg_db, "l-slow", "l", 40.0, cpu_s=4.0,
             ops=[{"operatorType": "TableScanOperator", "getOutputWall": "30.00s"}])
    await detect_once(ctx)
    got = {r["query_id"]: r["cause"] for r in await pg_db.fetch("SELECT query_id, cause FROM anomalies_anomalies")}
    assert got == {
        "q-slow": "queueing", "p-slow": "plan_change", "g-slow": "data_growth", "l-slow": "connector_latency",
    }
    det = await pg_db.fetchval("SELECT cause_details FROM anomalies_anomalies WHERE query_id='l-slow'")
    assert det["matches"][0]["dominant_operator"]["operator"] == "TableScanOperator"
    assert len(opened) == 4 and opened[0]["kind"] == "anomaly" and opened[0]["dedup_key"].startswith("anomaly:")
