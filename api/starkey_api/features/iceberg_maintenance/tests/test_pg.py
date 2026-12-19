"""End-to-end against Postgres with the real jobs, schedules and iceberg_maintenance features and FakeTrino.

Needs STARKEY_TEST_DATABASE_URL (skipped otherwise). Trino is faked, so no running stack is required.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from starkey_api.features.iceberg_maintenance import worker
from starkey_api.features.jobs import engine
from starkey_api.testing.db import app_client, make_ctx
from starkey_api.testing.trino import FakeTrino

pytestmark = pytest.mark.pg_features("jobs", "schedules", "iceberg_maintenance")

FEATURES = ["jobs", "schedules", "iceberg_maintenance"]
OPTIMIZE_COLS = ["rewritten_data_files_count", "removed_delete_files_count", "added_data_files_count"]
POLICY = {
    "table_fqn": "iceberg.demo.t",
    "optimize_cron": "0 3 * * *",
    "expire_cron": "0 4 * * *",
    "orphan_cron": "0 5 * * 0",
    "retention_days": 7,
    "enabled": True,
}


@pytest.fixture(autouse=True)
def _fast_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, "EVENTS_WAIT_S", 0.0)
    monkeypatch.setattr(engine, "PAGE_WAIT_S", 0.05)
    engine._ACTIVE.clear()


@pytest.fixture
def trino() -> FakeTrino:
    t = FakeTrino()
    t.when("EXECUTE optimize", columns=OPTIMIZE_COLS, rows=[[2, 2, 1]], update_type="OPTIMIZE")
    return t


@pytest.fixture
def ctx(pg_db: Any, trino: FakeTrino) -> Any:
    return make_ctx(db=pg_db, trino=trino, admins="admin")


def _client(ctx: Any, user: str) -> Any:
    return app_client(FEATURES, ctx=ctx, user=user, run_migrations=False)


async def _drain(ctx: Any) -> None:
    tasks: set[asyncio.Task[Any]] = set()
    await engine.tick(ctx, tasks)
    if tasks:
        await asyncio.gather(*list(tasks))


async def test_policy_creates_jobs_and_schedules(ctx: Any) -> None:
    async with _client(ctx, "alice") as c:
        r = await c.post("/api/v1/iceberg_maintenance/policies", json=POLICY)
        assert r.status_code == 201, r.text
        pol = r.json()
        assert set(pol["job_ids"]) == {"optimize", "expire", "orphans"}
        assert set(pol["schedule_ids"]) == {"optimize", "expire", "orphans"}

        job = (await c.get(f"/api/v1/jobs/jobs/{pol['job_ids']['optimize']}")).json()
        assert job["name"] == "iceberg_maintenance.iceberg.demo.t.optimize"
        assert job["generated"] is True and job["generated_by"] == "iceberg_maintenance"
        ver = (await c.get(f"/api/v1/jobs/jobs/{job['id']}/versions/1")).json()
        assert ver["statements"][0]["sql"] == 'ALTER TABLE "iceberg"."demo"."t" EXECUTE optimize'

        scheds = await ctx.registry.service("schedules").list_for_target("job", job["id"])
        assert len(scheds) == 1 and scheds[0]["cron"] == "0 3 * * *" and scheds[0]["enabled"] is True

        assert (await c.post("/api/v1/iceberg_maintenance/policies", json=POLICY)).status_code == 409


async def test_short_retention_admin_only_and_sets_session(ctx: Any) -> None:
    body = {**POLICY, "table_fqn": "iceberg.demo.short", "retention_days": 3}
    async with _client(ctx, "alice") as c:
        assert (await c.post("/api/v1/iceberg_maintenance/policies", json=body)).status_code == 422
    async with _client(ctx, "admin") as c:
        r = await c.post("/api/v1/iceberg_maintenance/policies", json=body)
        assert r.status_code == 201, r.text
        expire_job = r.json()["job_ids"]["expire"]
        ver = (await c.get(f"/api/v1/jobs/jobs/{expire_job}/versions/1")).json()
        assert ver["session"] == {"iceberg.expire_snapshots_min_retention": "3d"}
        assert "'3d'" in ver["statements"][0]["sql"]


async def test_optimize_counts_are_stored(ctx: Any, trino: FakeTrino) -> None:
    async with _client(ctx, "alice") as c:
        pol = (await c.post("/api/v1/iceberg_maintenance/policies", json=POLICY)).json()
        sub = ctx.bus.subscribe("run.finished")
        await ctx.registry.service("jobs").enqueue_run(pol["job_ids"]["optimize"], "manual", {}, "alice")
        await _drain(ctx)
        evt = await sub.get(5)
        assert evt["state"] == "succeeded" and evt["target_type"] == "job"
        await worker.handle_finished(ctx, evt)

        res = (await c.get("/api/v1/iceberg_maintenance/results", params={"table": "iceberg.demo.t"})).json()
        assert res["total"] == 1
        item = res["items"][0]
        assert item["action"] == "optimize"
        assert item["result"]["counts"] == dict(zip(OPTIMIZE_COLS, [2, 2, 1], strict=True))
        assert any("EXECUTE optimize" in c_["sql"] for c_ in trino.calls)


async def test_disable_pauses_schedules_and_delete_cleans_up(ctx: Any) -> None:
    async with _client(ctx, "alice") as c:
        pol = (await c.post("/api/v1/iceberg_maintenance/policies", json=POLICY)).json()
        schedules = ctx.registry.service("schedules")
        jids = pol["job_ids"]

        r = await c.put(f"/api/v1/iceberg_maintenance/policies/{pol['id']}", json={**POLICY, "enabled": False})
        assert r.status_code == 200 and r.json()["enabled"] is False
        for jid in jids.values():
            assert all(s["enabled"] is False for s in await schedules.list_for_target("job", jid))

        r = await c.put(f"/api/v1/iceberg_maintenance/policies/{pol['id']}", json={**POLICY, "enabled": True})
        assert r.status_code == 200
        assert all(s["enabled"] for s in await schedules.list_for_target("job", jids["optimize"]))

        assert (await c.delete(f"/api/v1/iceberg_maintenance/policies/{pol['id']}")).status_code == 204
        assert (await c.get(f"/api/v1/iceberg_maintenance/policies/{pol['id']}")).status_code == 404
        assert all(s["enabled"] is False for s in await schedules.list_for_target("job", jids["expire"]))
        job = (await c.get(f"/api/v1/jobs/jobs/{jids['expire']}")).json()
        assert job["enabled"] is False
