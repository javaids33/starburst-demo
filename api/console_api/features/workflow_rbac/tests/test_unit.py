"""Unit tests: permission matrix, write guard, router and bundle provider with FakeDb / FakeTrino."""

from __future__ import annotations

import json
from typing import Any

import pytest

from console_api.core.bundles import PlanItem
from console_api.features.workflow_rbac import guard
from console_api.features.workflow_rbac.bundle import PATH, WorkflowRbacBundleProvider
from console_api.features.workflow_rbac.service import WorkflowRbacService
from console_api.testing.db import FakeDb, app_client, make_ctx
from console_api.testing.trino import FakeTrino

MEMBERS = [
    {"user_name": "vera", "role": "viewer"},
    {"user_name": "ed", "role": "editor"},
    {"user_name": "ada", "role": "admin"},
]
GRANTS = [{"team": "Sales", "catalog": "iceberg", "schema_name": "team_sales", "allow_write": True}]


def _db() -> FakeDb:
    return FakeDb().when(r"FROM teams_members", MEMBERS).when(r"FROM workflow_rbac_grants", GRANTS)


def _svc(db: FakeDb | None = None, **kw: Any) -> WorkflowRbacService:
    return WorkflowRbacService(make_ctx(db=db or _db(), **kw))


# role x action matrix: (user, action) -> allowed
MATRIX = [
    ("vera", "view", True), ("vera", "edit", False), ("vera", "run", False), ("vera", "manage", False),
    ("ed", "view", True), ("ed", "edit", True), ("ed", "run", True), ("ed", "manage", False),
    ("ada", "view", True), ("ada", "edit", True), ("ada", "run", True), ("ada", "manage", True),
    ("mallory", "view", False), ("mallory", "edit", False), ("mallory", "run", False),
    ("root", "manage", True),  # settings admin bypass
]


@pytest.mark.parametrize("user,action,ok", MATRIX)
async def test_permission_matrix(user: str, action: str, ok: bool) -> None:
    svc = _svc(admins="root")
    assert await svc.check(user, action, {"type": "job", "team": "Sales"}) is ok


async def test_unmanaged_or_teamless_resources_are_allowed() -> None:
    svc = _svc(FakeDb().when(r"FROM teams_members", []))
    assert await svc.check("anyone", "edit", {"team": "Ghost"})
    assert await svc.check("anyone", "edit", {"team": None})


async def test_registered_authz_and_service() -> None:
    async with app_client(["workflow_rbac"], db=_db(), user="vera", admins="root") as c:
        fn = c.ctx.registry.get("authz", "workflow_rbac")
        assert fn is not None and not await fn("vera", "edit", {"team": "Sales"})
        assert await fn("ed", "run", {"team": "Sales"})
        assert c.ctx.registry.service("workflow_rbac") is not None
        assert c.ctx.registry.get("bundle_provider", "workflow_rbac").order == 16


# ---------------------------------------------------------------- write guard


def test_guard_targets() -> None:
    sqls = {
        "INSERT INTO iceberg.sales.t SELECT 1": "iceberg.sales.t",
        "CREATE TABLE iceberg.x.t AS SELECT 1": "iceberg.x.t",
        "DELETE FROM iceberg.x.t WHERE a = 1": "iceberg.x.t",
        "DROP TABLE iceberg.x.t": "iceberg.x.t",
        "ALTER TABLE iceberg.x.t EXECUTE optimize": "iceberg.x.t",
    }
    for sql, want in sqls.items():
        assert [t[2] for t in guard.write_schemas(sql)] == [want], sql
    assert guard.write_schemas("SELECT * FROM iceberg.x.t") == []


async def test_check_writes_rejects_ungranted_schema_with_clear_message() -> None:
    svc = _svc()
    ok = await svc.check_writes("Sales", ["INSERT INTO iceberg.team_sales.t SELECT 1"])
    assert ok == []
    bad = await svc.check_writes(
        "Sales", [{"kind": "sql", "sql": "SELECT 1"}, {"kind": "sql", "sql": "CREATE TABLE iceberg.hr.pay AS SELECT 1"}]
    )
    assert len(bad) == 1 and bad[0]["statement"] == 1
    assert "iceberg.hr" in bad[0]["message"] and "Sales" in bad[0]["message"]


async def test_readonly_grant_and_wildcard() -> None:
    db = FakeDb().when(
        r"FROM workflow_rbac_grants",
        [
            {"team": "T", "catalog": "iceberg", "schema_name": "ro", "allow_write": False},
            {"team": "T", "catalog": "lake", "schema_name": "*", "allow_write": True},
        ],
    )
    svc = _svc(db)
    bad = await svc.check_writes("T", ["INSERT INTO iceberg.ro.t SELECT 1"])
    assert "read-only" in bad[0]["message"]
    assert await svc.check_writes("T", ["INSERT INTO lake.anything.t SELECT 1"]) == []
    assert await svc.check_writes(None, ["INSERT INTO iceberg.ro.t SELECT 1"]) == []
    # unqualified targets cannot be judged
    assert await svc.check_writes("T", ["INSERT INTO t SELECT 1"]) == []


# ---------------------------------------------------------------- router


async def test_check_writes_endpoint() -> None:
    async with app_client(["workflow_rbac"], db=_db(), user="ed") as c:
        r = await c.post(
            "/api/v1/workflow_rbac/check-writes",
            json={"team": "Sales", "statements": ["INSERT INTO iceberg.hr.t SELECT 1"]},
        )
        assert r.status_code == 200
        assert r.json()["ok"] is False and r.json()["violations"][0]["schema"] == "hr"
        r = await c.post("/api/v1/workflow_rbac/check-writes", json={"team": "Sales", "statements": "x"})
        assert r.status_code == 422


async def test_grants_crud_requires_admin() -> None:
    db = _db().when(r"INSERT INTO workflow_rbac_grants", [GRANTS[0]])
    db.when(r"DELETE FROM workflow_rbac_grants", rowcount=1)
    body = {"team": "Sales", "catalog": "iceberg", "schema_name": "team_sales"}
    async with app_client(["workflow_rbac"], db=db, user="ada", admins="root") as c:
        assert (await c.post("/api/v1/workflow_rbac/grants", json=body)).status_code == 403
        assert (await c.get("/api/v1/workflow_rbac/grants")).json()["total"] == 1
    async with app_client(["workflow_rbac"], db=db, user="root", admins="root") as c:
        r = await c.post("/api/v1/workflow_rbac/grants", json=body)
        assert r.status_code == 200 and r.json()["schema_name"] == "team_sales"
        bad = await c.post("/api/v1/workflow_rbac/grants", json={**body, "schema_name": 'x"y'})
        assert bad.status_code == 422
        assert (await c.delete("/api/v1/workflow_rbac/grants/Sales/iceberg/team_sales")).status_code == 200


async def test_bootstrap_creates_schema_and_grant() -> None:
    trino = FakeTrino().when(r"CREATE SCHEMA", rows=[])
    db = _db().when(r"INSERT INTO workflow_rbac_grants", [GRANTS[0]])
    async with app_client(["workflow_rbac"], db=db, trino=trino, user="ada", admins="root") as c:
        r = await c.post("/api/v1/workflow_rbac/teams/Sales/bootstrap")
        assert r.status_code == 200, r.text
        assert r.json()["schema"] == "team_sales"
        assert any("CREATE SCHEMA IF NOT EXISTS iceberg.team_sales" in x["sql"] for x in trino.calls)
        assert db.calls(r"INSERT INTO workflow_rbac_grants")
    async with app_client(["workflow_rbac"], db=db, trino=trino, user="ed", admins="root") as c:
        assert (await c.post("/api/v1/workflow_rbac/teams/Sales/bootstrap")).status_code == 403


# ---------------------------------------------------------------- bundle


async def test_bundle_export_plan_apply() -> None:
    ctx = make_ctx(db=_db().when(r"INSERT INTO workflow_rbac_grants", [GRANTS[0]]))
    prov = WorkflowRbacBundleProvider()
    files = await prov.export(ctx, None)
    assert files[0].path == PATH and json.loads(files[0].content)[0]["schema_name"] == "team_sales"
    items = await prov.plan(ctx, {PATH: files[0].content})
    assert [i.action for i in items] == ["noop"]
    want = [{"team": "Sales", "catalog": "iceberg", "schema_name": "new", "allow_write": True}]
    items = await prov.plan(ctx, {PATH: json.dumps(want).encode()})
    assert items[0].action == "create"
    assert (await prov.apply(ctx, items[0])).status == "ok"
    assert (await prov.plan(ctx, {PATH: b"{"}))[0].action == "blocked"
    assert (await prov.apply(ctx, PlanItem("x", "workflow_rbac", "grant", "x", "noop"))).status == "skipped"
