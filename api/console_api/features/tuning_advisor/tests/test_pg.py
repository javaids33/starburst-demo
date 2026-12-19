"""Postgres tests: rules over real query_events rows, idempotent run, dismiss semantics."""

from __future__ import annotations

import pytest

from console_api.testing import make_ctx
from console_api.testing.trino import FakeTrino

pytestmark = pytest.mark.pg_features("tuning_advisor")

INSERT = """
INSERT INTO query_events (query_id, internal, state, user_name, resource_group, end_time, queued_s, planning_s,
    wall_s, spilled_bytes, peak_user_memory_bytes, error_code, tables, completed_seq)
VALUES (%s, false, %s, %s, %s, now(), %s, %s, %s, %s, %s, %s, %s, nextval('query_events_completed_seq'))
"""


async def _q(db, qid, state="FINISHED", user="alice", rg="global", queued=0.1, planning=0.1, wall=10.0,
             spilled=0, peak=1024**3, err=None, tables=()):
    await db.execute(INSERT, qid, state, user, rg, queued, planning, wall, spilled, peak, err, list(tables))


async def _ctx(pg_db):
    return make_ctx(db=pg_db, trino=FakeTrino().when("manifests", rows=[[400]]))


async def _run(ctx):
    from console_api.features.tuning_advisor.worker import run_rules

    return await run_rules(ctx)


async def test_rules_fire_and_run_is_idempotent(pg_db):
    for i in range(12):
        await _q(pg_db, f"qq{i}", rg="adhoc", queued=20.0 if i < 6 else 0.1)
    for i in range(3):
        await _q(pg_db, f"sp{i}", user="spiller", spilled=10**9)
        await _q(pg_db, f"tl{i}", state="FAILED", user="slow", err="EXCEEDED_TIME_LIMIT", wall=300.0)
    for i in range(6):
        await _q(pg_db, f"pl{i}", user="planner", planning=5.0, wall=10.0, tables=["iceberg.s.t"])
    ctx = await _ctx(pg_db)
    res = await _run(ctx)
    assert res["errors"] == {}
    rows = await pg_db.fetch(
        "SELECT rule_id, scope_name, jsonb_array_length(evidence) AS ev FROM tuning_advisor_findings"
    )
    got = {(r["rule_id"], r["scope_name"]) for r in rows}
    assert {("R1", "adhoc"), ("R2", "spiller"), ("R3", "slow/query_max_run_time"), ("R4", "iceberg.s.t")} <= got
    assert all(r["ev"] >= 3 for r in rows)
    n = await pg_db.fetchval("SELECT count(*) FROM tuning_advisor_findings")
    first = await pg_db.fetchval("SELECT min(first_seen) FROM tuning_advisor_findings")
    await _run(ctx)
    assert await pg_db.fetchval("SELECT count(*) FROM tuning_advisor_findings") == n
    assert await pg_db.fetchval("SELECT min(first_seen) FROM tuning_advisor_findings") == first


async def test_non_firing_and_internal_excluded(pg_db):
    for i in range(12):
        await _q(pg_db, f"ok{i}")
    await pg_db.execute("UPDATE query_events SET internal = true")
    await _q(pg_db, "int1", queued=99.0)
    await pg_db.execute("UPDATE query_events SET internal = true WHERE query_id = 'int1'")
    res = await _run(await _ctx(pg_db))
    assert res["findings"] == 0


async def test_dismissed_stays_dismissed_until_severity_worsens(pg_db):
    from console_api.features.tuning_advisor.rules import Finding
    from console_api.features.tuning_advisor.worker import save_finding

    ctx = await _ctx(pg_db)

    def f(sev):
        return Finding("R2", sev, "session", "alice", "t", "r", [{"query_id": "a"}] * 3, {})

    fid = await save_finding(ctx, f("warning"))
    await pg_db.execute(
        "UPDATE tuning_advisor_findings SET status='dismissed', baseline_severity=severity WHERE id=%s", fid
    )
    await save_finding(ctx, f("warning"))
    assert await pg_db.fetchval("SELECT status FROM tuning_advisor_findings WHERE id=%s", fid) == "dismissed"
    await save_finding(ctx, f("info"))
    assert await pg_db.fetchval("SELECT status FROM tuning_advisor_findings WHERE id=%s", fid) == "dismissed"
    await save_finding(ctx, f("critical"))
    assert await pg_db.fetchval("SELECT status FROM tuning_advisor_findings WHERE id=%s", fid) == "open"
