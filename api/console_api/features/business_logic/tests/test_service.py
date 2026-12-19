from __future__ import annotations

from typing import Any

import pytest

from console_api.features.business_logic import service, worker
from console_api.features.business_logic.bundle import BusinessLogicBundleProvider
from console_api.testing.db import app_client
from console_api.testing.trino import FakeTrino

pytestmark = pytest.mark.pg_features("business_logic")

BASE = "/api/v1/business_logic"
VIEW = {"kind": "view", "fqname": "iceberg.demo.v_t", "sql": "SELECT * FROM iceberg.demo.t", "description": "all t"}
ROUTINE = {"kind": "routine", "fqname": "memory.bl.add_one",
           "sql": "CREATE FUNCTION memory.bl.add_one(x integer) RETURNS integer RETURN x + 1"}


def sqls(t: FakeTrino) -> list[str]:
    return [c["sql"] for c in t.calls]


def _client(ctx: Any, user: str = "admin") -> Any:
    return app_client(["sql_lint", "business_logic"], ctx=ctx, user=user, run_migrations=False)


async def test_crud_and_versions(ctx: Any) -> None:
    async with _client(ctx) as c:
        r = await c.post(f"{BASE}/assets", json=VIEW)
        assert r.status_code == 201, r.text
        a = r.json()
        assert a["current_version"] == 1 and a["deployed"] is False
        assert (await c.post(f"{BASE}/assets", json=VIEW)).status_code == 409
        assert (await c.post(f"{BASE}/assets", json={**VIEW, "fqname": "bad"})).status_code == 422
        r = await c.put(f"{BASE}/assets/{a['id']}", json={"sql": "SELECT a FROM iceberg.demo.t", "note": "n"})
        assert r.json()["current_version"] == 2
        # unchanged sql does not bump the version
        r = await c.put(f"{BASE}/assets/{a['id']}", json={"sql": "SELECT a FROM iceberg.demo.t;"})
        assert r.json()["current_version"] == 2
        got = (await c.get(f"{BASE}/assets/iceberg.demo.v_t")).json()
        assert [v["version"] for v in got["versions"]] == [2, 1]
        assert (await c.get(f"{BASE}/assets")).json()["total"] == 1
        assert (await c.get(f"{BASE}/assets/")).status_code == 200
        assert (await c.get(f"{BASE}/assets?kind=routine")).json()["total"] == 0
        assert (await c.get(f"{BASE}/assets/999")).status_code == 404
        assert (await c.delete(f"{BASE}/assets/{a['id']}")).status_code == 204


async def test_delete_and_deploy_require_admin(ctx: Any) -> None:
    async with _client(ctx, "bob") as c:
        a = (await c.post(f"{BASE}/assets", json=VIEW)).json()
        assert (await c.post(f"{BASE}/assets/{a['id']}/deploy")).status_code == 403
        assert (await c.delete(f"{BASE}/assets/{a['id']}")).status_code == 403


async def test_deploy_view_runs_create_or_replace_and_comment(ctx: Any, trino: FakeTrino) -> None:
    async with _client(ctx) as c:
        a = (await c.post(f"{BASE}/assets", json=VIEW)).json()
        r = await c.post(f"{BASE}/assets/{a['id']}/deploy")
        assert r.status_code == 200, r.text
        assert r.json()["deployed_version"] == 1 and r.json()["stale"] is False
    ran = sqls(trino)
    assert any(s.startswith("CREATE OR REPLACE VIEW iceberg.demo.v_t AS") for s in ran)
    assert "COMMENT ON VIEW iceberg.demo.v_t IS 'all t'" in ran


async def test_invalid_sql_errors_without_side_effects(ctx: Any, trino: FakeTrino) -> None:
    async with _client(ctx) as c:
        a = (await c.post(f"{BASE}/assets", json={**VIEW, "fqname": "iceberg.demo.bad",
                                                   "sql": "SELECT * FROM iceberg.demo.nope"})).json()
        v = (await c.post(f"{BASE}/assets/{a['id']}/validate")).json()
        assert v["ok"] is False and v["diagnostics"][0]["severity"] == "error"
        r = await c.post(f"{BASE}/assets/{a['id']}/deploy")
        assert r.status_code == 422
        assert r.json()["detail"]["diagnostics"]
        row = (await c.get(f"{BASE}/assets/{a['id']}")).json()
        assert row["deployed_version"] is None
    assert not any("CREATE OR REPLACE VIEW" in s and not s.startswith("EXPLAIN") for s in sqls(trino))
    assert not any(s.startswith("COMMENT") for s in sqls(trino))


async def test_dependencies_list_table(ctx: Any) -> None:
    async with _client(ctx) as c:
        a = (await c.post(f"{BASE}/assets", json=VIEW)).json()
        d = (await c.get(f"{BASE}/assets/{a['id']}/dependencies")).json()
        assert d["reads"] == ["iceberg.demo.t"]


async def test_routine_outside_memory_is_400(ctx: Any, trino: FakeTrino) -> None:
    async with _client(ctx) as c:
        bad = {**ROUTINE, "fqname": "iceberg.bl.add_one",
               "sql": "CREATE FUNCTION iceberg.bl.add_one(x integer) RETURNS integer RETURN x + 1"}
        a = (await c.post(f"{BASE}/assets", json=bad)).json()
        assert (await c.post(f"{BASE}/assets/{a['id']}/deploy")).status_code == 400
        assert (await c.post(f"{BASE}/assets", json={**ROUTINE, "sql": "SELECT 1", "fqname": "memory.bl.x"})
                ).status_code == 422
        ok = (await c.post(f"{BASE}/assets", json=ROUTINE)).json()
        assert (await c.post(f"{BASE}/assets/{ok['id']}/deploy")).status_code == 200
    assert any(s.startswith("CREATE OR REPLACE FUNCTION memory.bl.add_one") for s in sqls(trino))


async def test_snippet_not_deployable(ctx: Any) -> None:
    async with _client(ctx) as c:
        a = (await c.post(f"{BASE}/assets", json={"kind": "snippet", "fqname": "daily_filter",
                                                   "sql": "WHERE d > current_date - INTERVAL '1' DAY"})).json()
        assert (await c.post(f"{BASE}/assets/{a['id']}/deploy")).status_code == 400


async def test_bundle_round_trip(ctx: Any, trino: FakeTrino) -> None:
    async with _client(ctx) as c:
        v = (await c.post(f"{BASE}/assets", json=VIEW)).json()
        await c.post(f"{BASE}/assets/{v['id']}/deploy")
        await c.post(f"{BASE}/assets", json=ROUTINE)
        await c.post(f"{BASE}/assets", json={"kind": "snippet", "fqname": "s1", "sql": "SELECT 1"})
    p = BusinessLogicBundleProvider()
    files = await p.export(ctx, None)
    paths = sorted(f.path for f in files)
    assert "business_logic/assets/iceberg.demo.v_t.sql" in paths
    assert "business_logic/assets/iceberg.demo.v_t.meta.json" in paths
    assert files == await p.export(ctx, None)  # deterministic
    only = await p.export(ctx, {"business_logic": ["s1"]})
    assert len(only) == 2
    payload = {f.path: f.content for f in files}
    plan = await p.plan(ctx, payload)
    assert {i.action for i in plan} == {"noop"}

    await ctx.db.execute("DELETE FROM business_logic_assets")
    plan = await p.plan(ctx, payload)
    assert {i.action for i in plan} == {"create"} and len(plan) == 3
    for item in plan:
        res = await p.apply(ctx, item)
        assert res.status == "ok", res.message
    assert {i.action for i in await p.plan(ctx, payload)} == {"noop"}
    view = await service.get_asset(ctx.db, "iceberg.demo.v_t")
    assert view["deployed_version"] == 1 and view["description"] == "all t"
    assert (await service.get_asset(ctx.db, "memory.bl.add_one"))["deployed_version"] is None

    payload["business_logic/assets/s1.sql"] = b"SELECT 2\n"
    plan = await p.plan(ctx, payload)
    assert [i.action for i in plan if i.name == "s1"] == ["update"]
    res = await p.apply(ctx, next(i for i in plan if i.name == "s1"))
    assert res.status == "ok" and (await service.get_asset(ctx.db, "s1"))["current_version"] == 2


async def test_bundle_blocks_bad_items(ctx: Any) -> None:
    p = BusinessLogicBundleProvider()
    files = {
        "business_logic/assets/memory.bl.f.meta.json": b'{"kind": "routine", "fqname": "memory.bl.f"}',
        "business_logic/assets/x.meta.json": b"not json",
    }
    plan = await p.plan(ctx, files)
    assert {i.action for i in plan} == {"blocked"}


async def test_routines_redeployed_after_restart(ctx: Any, trino: FakeTrino) -> None:
    async with _client(ctx) as c:
        a = (await c.post(f"{BASE}/assets", json=ROUTINE)).json()
        await c.post(f"{BASE}/assets/{a['id']}/deploy")
        await c.post(f"{BASE}/assets", json={**ROUTINE, "fqname": "memory.bl.undeployed",
                                              "sql": "CREATE FUNCTION memory.bl.undeployed() RETURNS int RETURN 1"})
    trino.calls.clear()  # simulated Trino restart: functions are gone
    out = await worker.redeploy_routines(ctx)
    assert out == {"memory.bl.add_one": "ok"}
    assert [s for s in sqls(trino) if s.startswith("CREATE OR REPLACE FUNCTION")] == [
        "CREATE OR REPLACE FUNCTION memory.bl.add_one(x integer) RETURNS integer RETURN x + 1"]
