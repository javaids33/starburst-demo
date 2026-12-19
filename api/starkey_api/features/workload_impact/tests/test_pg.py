"""Postgres tests of the worker against real incidents + classifier tables (needs STARKEY_TEST_DATABASE_URL)."""

from __future__ import annotations

import os
from typing import Any

import pytest

from starkey_api.features.incidents.service import IncidentsService
from starkey_api.features.workload_impact import worker
from starkey_api.testing import make_ctx

pytestmark = [
    pytest.mark.skipif(not os.environ.get("STARKEY_TEST_DATABASE_URL"), reason="STARKEY_TEST_DATABASE_URL not set"),
    pytest.mark.pg_features("incidents", "workload_classifier", "workload_impact"),
]

_seq = 0


async def event(db: Any, qid: str, wtype: str, *, app: str = "sales", state: str = "FAILED",
                code: str | None = "TABLE_NOT_FOUND", ago: str = "2 minutes", fp: str = "fp1", user: str = "alice",
                internal: bool = False) -> None:
    global _seq
    _seq += 1
    await db.execute(
        "INSERT INTO query_events (query_id, source, user_name, internal, end_time, completed_seq, state, "
        "query_type, error_code, fingerprint, tables) "
        "VALUES (%s, 'x', %s, %s, now() - %s::interval, %s, %s, 'SELECT', %s, %s, %s)",
        qid, user, internal, ago, _seq, state, code, fp, ["iceberg.s.t"],
    )
    await db.execute(
        "INSERT INTO workload_classifier_query_class (query_id, workload_type, app_name) VALUES (%s, %s, %s)",
        qid, wtype, app,
    )


def mkctx(db: Any) -> Any:
    ctx = make_ctx(db=db)
    ctx.registry.register("service", "incidents", IncidentsService(ctx))
    return ctx


async def incidents(db: Any) -> list[dict[str, Any]]:
    return await db.fetch("SELECT * FROM incidents_incidents WHERE kind = 'workload_impact' ORDER BY id")


async def test_two_dashboard_failures_open_one_incident_count_two(pg_db):
    ctx = mkctx(pg_db)
    await event(pg_db, "q1", "dashboard")
    await worker.tick(ctx)
    assert await incidents(pg_db) == []  # one dashboard failure is below the threshold
    await event(pg_db, "q2", "dashboard", user="bob")
    await worker.tick(ctx)
    rows = await incidents(pg_db)
    assert len(rows) == 1 and rows[0]["count"] == 2 and rows[0]["dedup_key"] == "wi:sales:TABLE_NOT_FOUND"
    assert rows[0]["title"] == "sales failing: TABLE_NOT_FOUND"
    d = rows[0]["detail"]
    assert d["failure_count"] == 2 and d["affected_users"] == ["alice", "bob"] and d["tables"] == ["iceberg.s.t"]
    assert d["sample_query_id"] in ("q1", "q2")
    assert len(ctx.bus.published("incident.opened")) == 1
    await worker.tick(ctx)  # idempotent: no new failures, no count bump
    assert (await incidents(pg_db))[0]["count"] == 2


async def test_prod_app_single_failure_opens_critical(pg_db):
    ctx = mkctx(pg_db)
    await event(pg_db, "p1", "prod_app", app="orders", code="EXCEEDED_TIME_LIMIT")
    await worker.tick(ctx)
    rows = await incidents(pg_db)
    assert len(rows) == 1 and rows[0]["severity"] == "critical" and rows[0]["count"] == 1


async def test_adhoc_and_internal_ignored(pg_db):
    ctx = mkctx(pg_db)
    for i in range(3):
        await event(pg_db, f"a{i}", "adhoc")
        await event(pg_db, f"i{i}", "dashboard", app="int", internal=True)
    await worker.tick(ctx)
    assert await incidents(pg_db) == []


async def test_success_of_same_fingerprint_resolves(pg_db):
    ctx = mkctx(pg_db)
    await event(pg_db, "f1", "prod_app", app="orders", ago="3 minutes")
    await worker.tick(ctx)
    assert len(await incidents(pg_db)) == 1
    await event(pg_db, "ok1", "prod_app", app="orders", state="FINISHED", code=None, ago="1 minute")
    out = await worker.tick(ctx)
    assert out["resolved"] == ["wi:orders:TABLE_NOT_FOUND"]
    assert (await incidents(pg_db))[0]["status"] == "resolved"
    assert await pg_db.fetchval("SELECT count(*) FROM workload_impact_state") == 0


async def test_resolved_incident_does_not_reopen_on_later_ticks(pg_db):
    ctx = mkctx(pg_db)
    await event(pg_db, "f1", "prod_app", app="orders", ago="3 minutes")
    await worker.tick(ctx)
    await event(pg_db, "ok1", "prod_app", app="orders", state="FINISHED", code=None, ago="1 minute")
    assert (await worker.tick(ctx))["resolved"] == ["wi:orders:TABLE_NOT_FOUND"]
    for _ in range(2):
        out = await worker.tick(ctx)
        assert out["opened"] == [] and out["resolved"] == []
    assert (await incidents(pg_db))[0]["status"] == "resolved"
    # a genuinely new failure re-opens it
    await event(pg_db, "f2", "prod_app", app="orders", ago="0 seconds")
    assert (await worker.tick(ctx))["opened"] == ["wi:orders:TABLE_NOT_FOUND"]


async def test_quiet_for_30_minutes_resolves(pg_db):
    ctx = mkctx(pg_db)
    await event(pg_db, "f1", "prod_app", app="orders", ago="2 minutes")
    await worker.tick(ctx)
    await pg_db.execute("DELETE FROM workload_impact_windows")
    await pg_db.execute("UPDATE query_events SET end_time = now() - interval '31 minutes'")  # time passes
    out = await worker.tick(ctx)
    assert out["resolved"] == ["wi:orders:TABLE_NOT_FOUND"]


async def test_works_without_anomalies_and_with_anomalies(pg_db):
    ctx = mkctx(pg_db)
    assert await pg_db.fetchval("SELECT to_regclass('anomalies_open') IS NULL")
    await worker.tick(ctx)  # no anomalies view: no error
    await pg_db.execute(
        "CREATE TABLE anomalies_open (query_id text, direction text)"
    )
    await event(pg_db, "s1", "dashboard", app="bi", state="FINISHED", code=None)
    await event(pg_db, "other", "adhoc", app="bi", state="FINISHED", code=None)
    await pg_db.execute("INSERT INTO anomalies_open VALUES ('s1', 'slower'), ('other', 'slower')")
    await worker.tick(ctx)
    rows = await incidents(pg_db)
    assert [r["title"] for r in rows] == ["bi running slower than baseline"]
