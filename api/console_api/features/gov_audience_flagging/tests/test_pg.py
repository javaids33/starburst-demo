"""Postgres tests against real tables (needs CONSOLE_TEST_DATABASE_URL)."""

from __future__ import annotations

import os

import pytest

from console_api.features.gov_audience_flagging.worker import tick
from console_api.features.impact_analysis.service import ImpactService
from console_api.features.incidents.service import IncidentsService
from console_api.testing import make_ctx

pytestmark = [
    pytest.mark.skipif(not os.environ.get("CONSOLE_TEST_DATABASE_URL"), reason="CONSOLE_TEST_DATABASE_URL not set"),
    pytest.mark.pg_features("gov_sensitive_reads", "impact_analysis", "incidents", "teams", "gov_audience_flagging"),
]


async def read(db, qid, user, source, tags, col="email"):
    await db.execute(
        "INSERT INTO gov_sensitive_reads_reads "
        "(query_id, ts, user_name, source, client_tags, fqn, column_name, sensitivity) "
        "VALUES (%s, now(), %s, %s, %s, 'iceberg.s.t', %s, 'pii')", qid, user, source, tags, col,
    )


async def mk(db):
    ctx = make_ctx(db=db)
    ctx.registry.register("service", "impact_analysis", ImpactService(ctx))
    ctx.registry.register("service", "incidents", IncidentsService(ctx))
    ctx.registry.register("service", "teams", object())
    await db.execute(
        "INSERT INTO impact_analysis_consumers (name, kind, match_client_tag, audience_scope) VALUES "
        "('Org board', 'dashboard', '^tableau$', 'org'), ('Team board', 'dashboard', '^looker$', 'team')"
    )
    return ctx


async def test_org_flagged_team_not_no_dupes_waiver_sticks(pg_db):
    ctx = await mk(pg_db)
    await read(pg_db, "q1", "a", "x", ["tableau"])
    await read(pg_db, "q2", "b", "x", ["looker"])
    assert await tick(ctx) == 1
    assert await tick(ctx) == 0
    await read(pg_db, "q3", "c", "x", ["tableau"])
    assert await tick(ctx) == 0
    flags = await pg_db.fetch("SELECT * FROM gov_audience_flagging_flags")
    assert len(flags) == 1 and flags[0]["consumer_label"] == "Org board"
    inc = await pg_db.fetch("SELECT * FROM incidents_incidents WHERE kind = 'sensitive_exposure'")
    assert len(inc) == 1
    await pg_db.execute("UPDATE gov_audience_flagging_flags SET status = 'waived'")
    await read(pg_db, "q4", "c", "x", ["tableau"])
    await tick(ctx)
    flags = await pg_db.fetch("SELECT * FROM gov_audience_flagging_flags")
    assert len(flags) == 1 and flags[0]["status"] == "waived"


async def test_unregistered_service_account(pg_db):
    ctx = await mk(pg_db)
    await read(pg_db, "q1", "svc_etl", "x", [])
    assert await tick(ctx) == 1
    f = (await pg_db.fetch("SELECT * FROM gov_audience_flagging_flags"))[0]
    assert f["reason"] == "unregistered consumer"
