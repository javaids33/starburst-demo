from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from console_api.features.dags import engine
from console_api.features.mv_groups import FEATURE, service

from .conftest import FakeJobs, FakeMv, add_mv, fq

pytestmark = pytest.mark.pg_features("dags", "managed_mv", "mv_groups")


def client(ctx: Any, user: str = "admin") -> AsyncClient:
    app = FastAPI()
    app.state.ctx = ctx
    app.include_router(FEATURE.router, prefix="/api/v1/mv_groups")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t", headers={"X-Console-User": user})


async def fan_in(ctx: Any, jobs: FakeJobs) -> tuple[list[int], int]:
    srcs = [await add_mv(ctx, jobs, f"s{i}", ["iceberg.raw.t"]) for i in range(1, 5)]
    final = await add_mv(ctx, jobs, "final", [fq(f"s{i}") for i in range(1, 5)] + ["iceberg.raw.other"])
    return srcs, final


async def make_group(ctx: Any, final: int, name: str = "g") -> dict[str, Any]:
    return await service.create_group(ctx, {"name": name, "target_mv": final}, "admin")


async def test_closure_and_generated_dag(ctx: Any, jobs: FakeJobs) -> None:
    srcs, final = await fan_in(ctx, jobs)
    g = await make_group(ctx, final)
    assert g["target_fqn"] == fq("final") and g["dag_id"] and g["dag_name"] == "mvg_g"
    dag = await ctx.db.fetchrow("SELECT * FROM dags_dags WHERE name = 'mvg_g'")
    assert dag["generated"] and dag["generated_by"] == "mv_groups"
    ver = await ctx.db.fetchrow("SELECT * FROM dags_versions WHERE dag_id = %s", dag["id"])
    assert {n["key"] for n in ver["nodes"]} == {fq(f"s{i}") for i in range(1, 5)} | {fq("final")}
    assert len(ver["edges"]) == 4
    held = {n["key"]: bool(n.get("hold_until_fresh")) for n in ver["nodes"]}
    assert held[fq("final")] and not held[fq("s1")]


async def test_parallel_sources_then_final(ctx: Any, jobs: FakeJobs) -> None:
    _, final = await fan_in(ctx, jobs)
    g = await make_group(ctx, final)
    out = await service.refresh(ctx, g["id"], run_as="admin")
    assert out["plan"]["order"][-1] == fq("final") and len(out["plan"]["order"]) == 5
    await engine.tick(ctx)
    assert jobs.active() == sorted(f"mv.{fq(f's{i}')}" for i in range(1, 5))  # four in parallel, final waits
    for i in range(1, 5):
        jobs.finish(f"mv.{fq(f's{i}')}")
    await engine.tick(ctx)
    assert jobs.active() == [f"mv.{fq('final')}"]
    jobs.finish(f"mv.{fq('final')}")
    await engine.tick(ctx)
    assert await ctx.db.fetchval("SELECT state FROM dags_runs WHERE id = %s", out["run_id"]) == "succeeded"


async def test_failure_holds_target_with_reason(ctx: Any, jobs: FakeJobs) -> None:
    _, final = await fan_in(ctx, jobs)
    g = await make_group(ctx, final)
    out = await service.refresh(ctx, g["id"], run_as="admin")
    await engine.tick(ctx)
    jobs.finish(f"mv.{fq('s2')}", "failed", error="boom: table missing")
    for i in (1, 3, 4):
        jobs.finish(f"mv.{fq(f's{i}')}")  # others still refresh
    await engine.tick(ctx)
    assert jobs.active() == []
    states = {r["node_key"]: r["state"] for r in await ctx.db.fetch(
        "SELECT node_key, state FROM dags_node_runs WHERE dag_run_id = %s", out["run_id"])}
    assert states[fq("final")] == "held" and states[fq("s1")] == "succeeded" and states[fq("s2")] == "failed"
    st = await service.status(ctx, g["id"])  # no refresh row yet: error comes from the dags hold reason
    assert "boom: table missing" in st["hold_reason"]
    await ctx.db.execute(
        "INSERT INTO managed_mv_refreshes (mv_id, state, error) SELECT id, 'failed', 'refresh row error' "
        "FROM managed_mv_defs WHERE name = 's2'")
    st = await service.status(ctx, g["id"])
    assert st["hold_reason"].startswith(f"held: upstream {fq('s2')} failed at ")
    assert "refresh row error" in st["hold_reason"]
    tgt = next(n for n in st["nodes"] if n["is_target"])
    assert tgt["state"] == "held" and tgt["icon"] == "held"
    s2 = next(n for n in st["nodes"] if n["mv"] == fq("s2"))
    assert s2["stale"] is True and s2["last_refresh_state"] == "failed"
    assert s2["last_refresh_error"] == "refresh row error"
    assert st["dag_id"] == str(g["dag_id"])


async def test_plan_omits_fresh_with_reason(ctx: Any, jobs: FakeJobs, mvs: FakeMv) -> None:
    srcs, final = await fan_in(ctx, jobs)
    g = await make_group(ctx, final)
    for sid in srcs[:3]:
        mvs.stale[sid] = False
    mvs.stale[srcs[3]] = True
    mvs.stale[final] = False
    p = await service.plan(ctx, g["id"])
    assert p["order"] == [fq("s4"), fq("final")]
    assert {s["mv"] for s in p["skipped"]} == {fq("s1"), fq("s2"), fq("s3")}
    assert all(s["reason"] == "skipped: fresh" for s in p["skipped"])
    out = await service.refresh(ctx, g["id"], run_as="admin")
    await engine.tick(ctx)
    assert jobs.active() == [f"mv.{fq('s4')}"]
    rows = {r["node_key"]: r["state"] for r in await ctx.db.fetch(
        "SELECT node_key, state FROM dags_node_runs WHERE dag_run_id = %s", out["run_id"])}
    assert rows[fq("s1")] == "skipped"


async def test_downstream_of_refreshing_mv_refreshes(ctx: Any, jobs: FakeJobs, mvs: FakeMv) -> None:
    a = await add_mv(ctx, jobs, "a", ["iceberg.raw.t"])
    b = await add_mv(ctx, jobs, "b", [fq("a")])
    c = await add_mv(ctx, jobs, "c", [fq("b")])
    g = await make_group(ctx, c)
    mvs.stale.update({a: True, b: False, c: False})
    p = await service.plan(ctx, g["id"])
    assert p["order"] == [fq("a"), fq("b"), fq("c")]
    assert p["refresh"][1]["reason"] == "upstream refreshing"


async def test_changed_definition_regenerates_edges(ctx: Any, jobs: FakeJobs) -> None:
    srcs, final = await fan_in(ctx, jobs)
    g = await make_group(ctx, final)
    assert await service.sync_all(ctx) == 0  # unchanged: no regeneration
    assert await ctx.db.fetchval("SELECT current_version FROM dags_dags WHERE id = %s", g["dag_id"]) == 1
    # s4 now also depends on a new MV x; final stops depending on s3
    await add_mv(ctx, jobs, "x", ["iceberg.raw.t"])
    await ctx.db.execute(
        "UPDATE managed_mv_defs SET depends_on = %s, updated_at = now() WHERE name = 's4'", [fq("x")])
    await ctx.db.execute(
        "UPDATE managed_mv_defs SET depends_on = %s, updated_at = now() WHERE name = 'final'",
        [fq("s1"), fq("s2"), fq("s4")])
    assert await service.sync_all(ctx) == 1
    assert await ctx.db.fetchval("SELECT current_version FROM dags_dags WHERE id = %s", g["dag_id"]) == 2
    ver = await ctx.db.fetchrow("SELECT * FROM dags_versions WHERE dag_id = %s AND version = 2", g["dag_id"])
    pairs = {(e["from"], e["to"]) for e in ver["edges"]}
    assert (fq("x"), fq("s4")) in pairs and (fq("s3"), fq("final")) not in pairs
    assert fq("s3") not in {n["key"] for n in ver["nodes"]}


async def test_cycle_in_defs_does_not_break_sync(ctx: Any, jobs: FakeJobs) -> None:
    a = await add_mv(ctx, jobs, "a", [fq("b")])
    await add_mv(ctx, jobs, "b", [fq("a")])
    g = await make_group(ctx, a)
    assert g["dag_id"] and g["target_fqn"] == fq("a")


async def test_api(ctx: Any, jobs: FakeJobs) -> None:
    _, final = await fan_in(ctx, jobs)
    async with client(ctx) as c:
        bad = {"name": "bad name!", "target_mv": final}
        assert (await c.post("/api/v1/mv_groups/groups", json=bad)).status_code == 422
        assert (await c.post("/api/v1/mv_groups/groups", json={"name": "g", "target_mv": 9999})).status_code == 422
        r = await c.post("/api/v1/mv_groups/groups", json={"name": "api", "target_mv": fq("final")})
        assert r.status_code == 201, r.text
        gid = r.json()["id"]
        assert (await c.post("/api/v1/mv_groups/groups", json={"name": "api", "target_mv": final})).status_code == 409
        lst = (await c.get("/api/v1/mv_groups/groups")).json()
        assert lst["total"] == 1 and (await c.get("/api/v1/mv_groups/groups/")).status_code == 200
        pl = (await c.get(f"/api/v1/mv_groups/groups/{gid}/plan")).json()
        assert len(pl["order"]) == 5 and pl["skipped"] == []
        assert (await c.get("/api/v1/mv_groups/groups/nope/plan")).status_code == 404
        r = await c.post(f"/api/v1/mv_groups/groups/{gid}/refresh")
        assert r.status_code == 202 and r.json()["run_id"]
        fm = (await c.get(f"/api/v1/mv_groups/groups/for_mv/{final}")).json()
        assert fm["total"] == 1
        assert (await c.get(f"/api/v1/mv_groups/groups/{gid}/status")).json()["nodes"]
        assert (await c.put(f"/api/v1/mv_groups/groups/{gid}", json={"hold_until_fresh": False})).json()[
            "hold_until_fresh"] is False
    async with client(ctx, "bob") as c:
        assert (await c.delete(f"/api/v1/mv_groups/groups/{gid}")).status_code == 403
    async with client(ctx) as c:
        assert (await c.delete(f"/api/v1/mv_groups/groups/{gid}")).status_code == 200


def test_skipped_node_reason_says_fresh() -> None:
    sel = "skipped: not selected (only_nodes)"
    assert service._node_reason({"state": "skipped", "hold_reason": sel}) == "skipped: fresh"
    assert service._node_reason({"state": "skipped", "hold_reason": None}) == "skipped: fresh"
    assert service._node_reason({"state": "held", "hold_reason": "x"}) == "x"
    assert service._node_reason({"state": "succeeded", "hold_reason": None}) is None
    assert service._node_reason(None) is None
