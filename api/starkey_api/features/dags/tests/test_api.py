from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from starkey_api.features.dags import FEATURE, engine
from starkey_api.features.dags.registry_api import DagsService, schedule_target
from starkey_api.testing.db import assert_run_finished_once

from .conftest import FakeJobs, edges, nodes

pytestmark = pytest.mark.pg_features("dags")


def client(ctx: Any, user: str = "admin") -> AsyncClient:
    app = FastAPI()
    app.state.ctx = ctx
    app.include_router(FEATURE.router, prefix="/api/v1/dags")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t", headers={"X-Starkey-User": user})


async def test_crud_versions_validation(ctx: Any, jobs: FakeJobs) -> None:
    async with client(ctx) as c:
        body = {"name": "d1", "nodes": nodes("a", "b", "c"), "edges": edges(("a", "c"), ("b", "c"))}
        r = await c.post("/api/v1/dags/dags", json=body)
        assert r.status_code == 201, r.text
        did = r.json()["id"]
        assert r.json()["nodes"][0]["job_id"] == jobs.id("a")
        assert (await c.post("/api/v1/dags/dags", json=body)).status_code == 409
        cyc = {"name": "cy", "nodes": nodes("a", "b"), "edges": edges(("a", "b"), ("b", "a"))}
        r = await c.post("/api/v1/dags/dags", json=cyc)
        assert r.status_code == 422 and "a -> b -> a" in r.text.replace("b -> a -> b", "a -> b -> a")
        bad = {"name": "bad", "nodes": [{"key": "x", "job_id": "00000000-0000-0000-0000-000000000000"}]}
        r = await c.post("/api/v1/dags/dags", json=bad)
        assert r.status_code == 422 and "unknown job" in r.text
        assert (await c.post("/api/v1/dags/dags", json={"name": "s", "nodes": nodes("a"),
                                                         "edges": edges(("a", "a"))})).status_code == 422
        r = await c.put(f"/api/v1/dags/dags/{did}", json={"nodes": nodes("a", "d"), "edges": edges(("a", "d"))})
        assert r.status_code == 200 and r.json()["version"] == 2
        vs = (await c.get(f"/api/v1/dags/dags/{did}/versions")).json()
        assert [v["version"] for v in vs["items"]] == [2, 1] and vs["total"] == 2
        assert len(vs["items"][1]["nodes"]) == 3  # v1 untouched
        lst = (await c.get("/api/v1/dags/dags")).json()
        assert lst["total"] == 1 and (await c.get("/api/v1/dags/dags/")).status_code == 200
        assert (await c.get("/api/v1/dags/dags/nope-x")).status_code == 404
        assert (await c.delete(f"/api/v1/dags/dags/{did}")).status_code == 200


async def test_generated_read_only(ctx: Any, jobs: FakeJobs) -> None:
    svc = DagsService(ctx)
    gid = await svc.create_or_replace_generated("gen", nodes("a", "b"), edges(("a", "b")), "importer")
    assert await svc.create_or_replace_generated("gen", nodes("a", "b"), edges(("a", "b")), "importer") == gid
    assert await ctx.db.fetchval("SELECT current_version FROM dags_dags WHERE id = %s", gid) == 1
    await svc.create_or_replace_generated("gen", nodes("a", "b", "c"), edges(("a", "b")), "importer")
    assert await ctx.db.fetchval("SELECT current_version FROM dags_dags WHERE id = %s", gid) == 2
    async with client(ctx) as c:
        assert (await c.put(f"/api/v1/dags/dags/{gid}", json={"description": "x"})).status_code == 409
        assert (await c.delete(f"/api/v1/dags/dags/{gid}")).status_code == 409
        r = await c.post("/api/v1/dags/dags", json={"name": "g2", "nodes": nodes("a"), "generated": True})
        assert r.json()["generated"] is False  # callers cannot create generated DAGs
        # run is allowed on generated DAGs
        assert (await c.post(f"/api/v1/dags/dags/{gid}/run", json={})).status_code == 202


async def test_run_api_flow(ctx: Any, jobs: FakeJobs) -> None:
    async with client(ctx, "bob") as c:
        d = (await c.post("/api/v1/dags/dags", json={"name": "flow", "nodes": nodes("a", "b", "c"),
                                                      "edges": edges(("a", "c"), ("b", "c"))})).json()
        r = await c.post(f"/api/v1/dags/dags/{d['id']}/run", json={"params": {}, "run_as": "mallory"})
        assert r.status_code == 202
        rid = r.json()["run_id"]
        await engine.tick(ctx)
        assert jobs.enqueued[0]["run_as"] == "bob"  # non-admin cannot impersonate
        jobs.finish("a")
        jobs.finish("b", "failed", error="bad")
        await engine.tick(ctx)
        run = (await c.get(f"/api/v1/dags/runs/{rid}")).json()
        assert run["state"] == "failed" and {n["node_key"]: n["state"] for n in run["nodes"]}["c"] == "upstream_failed"
        lst = (await c.get(f"/api/v1/dags/runs?dag_id={d['id']}")).json()
        assert lst["total"] == 1 and lst["items"][0]["failed_nodes"] == 2
        r = await c.post(f"/api/v1/dags/runs/{rid}/retry_failed")
        assert r.status_code == 200 and r.json()["retried"] == ["b", "c"]
        assert (await c.post(f"/api/v1/dags/runs/{rid}/cancel")).status_code == 200
        assert (await c.post(f"/api/v1/dags/runs/{rid}/cancel")).status_code == 409
        assert (await c.post(f"/api/v1/dags/runs/{rid}/retry_failed")).status_code == 409
        assert (await c.get("/api/v1/dags/runs/not-a-uuid")).status_code == 404
        r = await c.post(f"/api/v1/dags/dags/{d['id']}/run", json={"only_nodes": ["zz"]})
        assert r.status_code == 422
        p = (await c.post(f"/api/v1/dags/dags/{d['id']}/plan", json={"only_nodes": ["c"]})).json()
        assert p["layers"] == [["c"]] and p["skipped"] == ["a", "b"]
    assert_run_finished_once(ctx.bus, rid)


async def test_rbac_denies(ctx: Any, jobs: FakeJobs) -> None:
    ctx.registry.register("authz", "workflow_rbac", lambda user, action, res: action != "run")
    async with client(ctx) as c:
        d = (await c.post("/api/v1/dags/dags", json={"name": "rb", "nodes": nodes("a")})).json()
        assert (await c.post(f"/api/v1/dags/dags/{d['id']}/run", json={})).status_code == 403


async def test_schedule_target_and_bundle(ctx: Any, jobs: FakeJobs) -> None:
    from starkey_api.features.dags import service
    from starkey_api.features.dags.bundle import DagsBundleProvider

    did = await service.create_dag(ctx, {"name": "sched", "nodes": nodes("a", "b"), "edges": edges(("a", "b"))},
                                   created_by="alice")
    rid = await schedule_target(ctx, did, {}, "cron")
    row = await ctx.db.fetchrow("SELECT trigger, state FROM dags_runs WHERE id = %s", rid)
    assert row["trigger"] == "cron" and row["state"] == "running"
    await DagsService(ctx).create_or_replace_generated("gen2", nodes("a"), [], "x")

    prov = DagsBundleProvider()
    files = await prov.export(ctx, None)
    assert [f.path for f in files] == ["dags/sched.yaml"]  # generated skipped
    text = files[0].content.decode()
    assert "job_name: a" in text and jobs.id("a") not in text  # jobs by NAME
    await ctx.db.execute("DELETE FROM dags_dags WHERE name = 'sched'")
    items = await prov.plan(ctx, {f.path: f.content for f in files})
    assert items[0].action == "create"
    assert (await prov.apply(ctx, items[0])).status == "ok"
    again = await prov.plan(ctx, {f.path: f.content for f in files})
    assert again[0].action == "noop"
    broken = files[0].content.replace(b"job_name: a", b"job_name: ghost")
    assert (await prov.plan(ctx, {"dags/sched.yaml": broken}))[0].action == "blocked"
