from __future__ import annotations

from typing import Any

import pytest

from console_api.features.jobs import service
from console_api.testing.db import app_client

from .conftest import drain, sql_job

pytestmark = pytest.mark.pg_features("jobs")


def _client(ctx: Any, user: str = "admin") -> Any:
    return app_client(["jobs"], ctx=ctx, user=user, run_migrations=False)


async def test_versioning_and_rollback(ctx: Any) -> None:
    async with _client(ctx) as c:
        r = await c.post("/api/v1/jobs/jobs", json=sql_job("v", "SELECT 1"))
        assert r.status_code == 201, r.text
        jid = r.json()["id"]
        r = await c.put(f"/api/v1/jobs/jobs/{jid}", json={"statements": [{"kind": "sql", "sql": "SELECT 2"}]})
        assert r.status_code == 200 and r.json()["version"] == 2
        v1 = (await c.get(f"/api/v1/jobs/jobs/{jid}/versions/1")).json()
        assert v1["statements"][0]["sql"] == "SELECT 1"
        r = await c.post(f"/api/v1/jobs/jobs/{jid}/rollback", json={"version": 1})
        assert r.status_code == 200 and r.json()["version"] == 3
        job = (await c.get(f"/api/v1/jobs/jobs/{jid}")).json()
        assert job["current_version"] == 3 and job["statements"][0]["sql"] == "SELECT 1"
        vs = (await c.get(f"/api/v1/jobs/jobs/{jid}/versions")).json()
        assert [v["version"] for v in vs["items"]] == [3, 2, 1]
        v2 = (await c.get(f"/api/v1/jobs/jobs/{jid}/versions/2")).json()
        assert v2["statements"][0]["sql"] == "SELECT 2"  # v2 unchanged by rollback
        assert (await c.get("/api/v1/jobs/jobs/")).json()["total"] == 1
        assert (await c.get("/api/v1/jobs/jobs/" + jid + "/versions/9")).status_code == 404


async def test_validation_and_conflicts(ctx: Any) -> None:
    async with _client(ctx) as c:
        base = sql_job("val")
        assert (await c.post("/api/v1/jobs/jobs", json={**base, "statements": []})).status_code == 422
        too_many = [{"kind": "sql", "sql": "SELECT 1"}] * 101
        assert (await c.post("/api/v1/jobs/jobs", json={**base, "statements": too_many})).status_code == 422
        ok = [{"kind": "sql", "sql": "SELECT 1"}] * 100
        assert (await c.post("/api/v1/jobs/jobs", json={**base, "statements": ok})).status_code == 201
        assert (await c.post("/api/v1/jobs/jobs", json=base)).status_code == 409
        bad = {**sql_job("undeclared", "SELECT ${x}")}
        assert (await c.post("/api/v1/jobs/jobs", json=bad)).status_code == 422
        assert (await c.get("/api/v1/jobs/jobs/nope")).status_code == 404


async def test_generated_job_cannot_be_edited(ctx: Any) -> None:
    jid = await service.create_job(ctx, sql_job("gen", generated=True, generated_by="dags"))
    async with _client(ctx) as c:
        assert (await c.put(f"/api/v1/jobs/jobs/{jid}", json={"description": "x"})).status_code == 409
        assert (await c.delete(f"/api/v1/jobs/jobs/{jid}")).status_code == 409
        assert (await c.post(f"/api/v1/jobs/jobs/{jid}/rollback", json={"version": 1})).status_code == 409
    # generators go through the registry service
    from console_api.features.jobs.registry_api import JobsService

    out = await JobsService(ctx).update_job(jid, {"statements": [{"kind": "sql", "sql": "SELECT 9"}]})
    assert out["version"] == 2


async def test_run_as_forced_for_non_admin(ctx: Any) -> None:
    async with _client(ctx, "bob") as c:
        jid = (await c.post("/api/v1/jobs/jobs", json=sql_job("ra"))).json()["id"]
        rid = (await c.post(f"/api/v1/jobs/jobs/{jid}/run", json={"run_as": "alice"})).json()["run_id"]
        assert (await c.get(f"/api/v1/jobs/runs/{rid}")).json()["run_as"] == "bob"
    async with _client(ctx, "admin") as c:
        rid = (await c.post(f"/api/v1/jobs/jobs/{jid}/run", json={"run_as": "alice"})).json()["run_id"]
        assert (await c.get(f"/api/v1/jobs/runs/{rid}")).json()["run_as"] == "alice"
    await drain(ctx)
    users = {c["user"] for c in ctx.trino.calls}
    assert users == {"bob", "alice"}


async def test_run_listing_get_and_cancel_endpoint(ctx: Any) -> None:
    async with _client(ctx) as c:
        jid = (await c.post("/api/v1/jobs/jobs", json=sql_job("rl", "SELECT 1", "SELECT 2"))).json()["id"]
        rid = (await c.post(f"/api/v1/jobs/jobs/{jid}/run", json={})).json()["run_id"]
        r = await c.get("/api/v1/jobs/runs", params={"job_id": jid, "state": "queued"})
        assert r.json()["total"] == 1 and r.json()["items"][0]["job_name"] == "rl"
        assert (await c.post(f"/api/v1/jobs/runs/{rid}/cancel")).json()["state"] == "cancelled"
        assert (await c.post(f"/api/v1/jobs/runs/{rid}/cancel")).status_code == 409
        run = (await c.get(f"/api/v1/jobs/runs/{rid}")).json()
        assert run["state"] == "cancelled" and run["statements"] == []
        rid2 = (await c.post(f"/api/v1/jobs/jobs/{jid}/run", json={})).json()["run_id"]
        await drain(ctx)
        run = (await c.get(f"/api/v1/jobs/runs/{rid2}")).json()
        assert run["state"] == "succeeded" and len(run["statements"]) == 2
        assert (await c.get("/api/v1/jobs/runs", params={"job_id": jid})).json()["total"] == 2
        assert (await c.get("/api/v1/jobs/runs/" + "0" * 8 + "-0000-0000-0000-" + "0" * 12)).status_code == 404
        assert (await c.post("/api/v1/jobs/jobs/" + jid + "/run", json={"params": {"zz": 1}})).status_code == 422


async def test_rbac_and_lint_hooks(ctx: Any) -> None:
    class Rbac:
        def check_writes(self, team: str | None, statements: list[Any]) -> list[str]:
            return ["write to forbidden.x"] if any("forbidden" in s["sql"] for s in statements) else []

    class Lint:
        def check(self, statements: list[str], catalog: str | None, schema: str | None) -> list[str]:
            return ["no WHERE"] if any("DELETE" in s for s in statements) else []

    async def authz(user: str, action: str, resource: dict[str, Any]) -> bool:
        return not (user == "mallory" or (action == "run" and resource["team"] == "locked"))

    ctx.registry.register("service", "workflow_rbac", Rbac())
    ctx.registry.register("service", "sql_lint", Lint())
    ctx.registry.register("authz", "workflow_rbac", authz)
    async with _client(ctx, "bob") as c:
        r = await c.post("/api/v1/jobs/jobs", json=sql_job("bad", "INSERT INTO forbidden.x.y SELECT 1", team="t"))
        assert r.status_code == 422
        r = await c.post("/api/v1/jobs/jobs", json=sql_job("ok", "DELETE FROM t", team="t"))
        assert r.status_code == 201 and r.json()["warnings"] == ["no WHERE"]
        jid = r.json()["id"]
        bad = [{"kind": "sql", "sql": "DELETE FROM forbidden.q"}]
        r = await c.put(f"/api/v1/jobs/jobs/{jid}", json={"statements": bad})
        assert r.status_code == 422
        locked = (await c.post("/api/v1/jobs/jobs", json=sql_job("lk", team="locked"))).json()["id"]
        assert (await c.post(f"/api/v1/jobs/jobs/{locked}/run", json={})).status_code == 403
    async with _client(ctx, "mallory") as c:
        assert (await c.post("/api/v1/jobs/jobs", json=sql_job("m"))).status_code == 403
        assert (await c.put(f"/api/v1/jobs/jobs/{jid}", json={"description": "x"})).status_code == 403


async def test_bundle_roundtrip(ctx: Any) -> None:
    from console_api.features.jobs.bundle import JobsBundleProvider

    await service.create_job(ctx, sql_job("exp", "SELECT 1", description="hi [console:{\"a\":1}]", team="t"))
    await service.create_job(ctx, sql_job("gen2", generated=True, generated_by="dags"))
    p = JobsBundleProvider()
    files = await p.export(ctx, None)
    assert [f.path for f in files] == ["jobs/exp.yaml"]
    assert b"console:" not in files[0].content and b"description: hi" in files[0].content
    items = await p.plan(ctx, {f.path: f.content for f in files})
    assert [i.action for i in items] == ["noop"]
    changed = files[0].content.replace(b"SELECT 1", b"SELECT 5")
    items = await p.plan(ctx, {"jobs/exp.yaml": changed, "jobs/new.yaml": changed.replace(b"name: exp", b"name: new")})
    assert {i.name: i.action for i in items} == {"exp": "update", "new": "create"}
    for i in items:
        assert (await p.apply(ctx, i)).status == "ok"
    assert (await service.get_job(ctx.db, "exp"))["current_version"] == 2
    assert await service.get_job(ctx.db, "new") is not None
