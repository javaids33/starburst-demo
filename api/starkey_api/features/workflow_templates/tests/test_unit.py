"""Unit tests: template logic, router contract with an in-memory fake DB, FakeTrino and a fake jobs service."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from starkey_api.features.workflow_templates import templates as T
from starkey_api.features.workflow_templates.router import router
from starkey_api.testing.db import FakeDb, make_ctx
from starkey_api.testing.trino import FakeTrino

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "001_workflow_templates.sql"
SEED_IDS = {
    "incremental_watermark_load",
    "dedupe_latest_per_key",
    "daily_snapshot",
    "iceberg_maintenance",
    "ctas_aggregate",
}


def seed_rows() -> list[dict[str, Any]]:
    """The seed definitions as JSON, parsed out of the migration's dollar-quoted blocks."""
    text = MIGRATION.read_text(encoding="utf-8")
    params = re.findall(r"\$p\$(.*?)\$p\$", text, re.S)
    bodies = re.findall(r"\$b\$(.*?)\$b\$", text, re.S)
    ids = re.findall(r"^\(\n    '([a-z_]+)',", text, re.M)
    assert len(params) == len(bodies) == len(ids) == 5
    return [
        {"id": i, "parameters": json.loads(p), "statements": json.loads(b)}
        for i, p, b in zip(ids, params, bodies, strict=True)
    ]


# ---------------------------------------------------------------- pure logic


def test_seeds_are_valid_templates() -> None:
    seeds = seed_rows()
    assert {s["id"] for s in seeds} == SEED_IDS
    for s in seeds:
        params, stmts = T.validate_definition(s["parameters"], s["statements"])
        assert stmts, s["id"]
        assert all(p["type"] in T.PARAM_TYPES for p in params)


def test_maintenance_seed_renders_for_a_table() -> None:
    tpl = next(s for s in seed_rows() if s["id"] == "iceberg_maintenance")
    params, stmts = T.validate_definition(tpl["parameters"], tpl["statements"])
    values = T.resolve_values(params, {"table": "Iceberg.Sales.Orders"})
    sql = T.render(stmts, params, values)
    assert sql[0] == "ALTER TABLE iceberg.sales.orders EXECUTE optimize"
    assert sql[1] == "ALTER TABLE iceberg.sales.orders EXECUTE expire_snapshots(retention_threshold => '7d')"


@pytest.mark.parametrize("bad", ['a"b', "a;drop table x", "a b", "a-b", "", "a.b.c.d", "a$snapshots", "1abc"])
def test_bad_identifiers_rejected(bad: str) -> None:
    with pytest.raises(T.TemplateError):
        T.coerce_value("col", "identifier", bad)


def test_identifier_and_table_shapes() -> None:
    assert T.coerce_value("c", "identifier", "orders.total") == "orders.total"
    assert T.coerce_value("t", "table", "IceBerg.Scratch.Orders") == "iceberg.scratch.orders"
    with pytest.raises(T.TemplateError):
        T.coerce_value("t", "table", "scratch.orders")  # table must be catalog.schema.table
    with pytest.raises(T.TemplateError):
        T.coerce_value("t", "table", 'iceberg.scratch."orders"')


def test_scalar_types() -> None:
    assert T.coerce_value("n", "int", 3) == 3
    with pytest.raises(T.TemplateError):
        T.coerce_value("n", "int", True)
    with pytest.raises(T.TemplateError):
        T.coerce_value("n", "int", "3")
    assert T.coerce_value("d", "date", "2026-12-18") == "2026-12-18"
    for bad in ("2026-02-30", "20261218", "yesterday", 5):
        with pytest.raises(T.TemplateError):
            T.coerce_value("d", "date", bad)


def test_string_values_are_escaped_literals() -> None:
    params, stmts = T.validate_definition(
        [{"name": "who", "type": "string"}], [{"kind": "sql", "sql": "SELECT ${who}"}]
    )
    sql = T.render(stmts, params, T.resolve_values(params, {"who": "o'brien"}))
    assert sql == ["SELECT 'o''brien'"]


def test_undeclared_reference_and_bad_definitions() -> None:
    with pytest.raises(T.TemplateError, match="undeclared"):
        T.validate_definition([], [{"kind": "sql", "sql": "SELECT ${x}"}])
    with pytest.raises(T.TemplateError):
        T.validate_definition([{"name": "a", "type": "blob"}], [{"kind": "sql", "sql": "SELECT 1"}])
    with pytest.raises(T.TemplateError):
        T.validate_definition([], [{"kind": "action", "action": "x"}])
    with pytest.raises(T.TemplateError):
        T.validate_definition([], [])


def test_resolve_defaults_required_and_unknown() -> None:
    params, _ = T.validate_definition(
        [{"name": "table", "type": "table"}, {"name": "retention", "type": "string", "default": "7d"}],
        [{"kind": "sql", "sql": "SELECT ${table}, ${retention}"}],
    )
    assert T.resolve_values(params, {"table": "a.b.c"}) == {"table": "a.b.c", "retention": "7d"}
    with pytest.raises(T.TemplateError, match="missing required"):
        T.resolve_values(params, {})
    with pytest.raises(T.TemplateError, match="unknown"):
        T.resolve_values(params, {"table": "a.b.c", "nope": 1})


def test_job_declarations_pin_values() -> None:
    params, _ = T.validate_definition(
        [{"name": "t", "type": "table"}, {"name": "n", "type": "int"}], [{"kind": "sql", "sql": "${t} ${n}"}]
    )
    decl = T.job_parameter_declarations(params, {"t": "a.b.c", "n": 4})
    assert decl == {
        "t": {"type": "identifier", "default": "a.b.c", "required": True},
        "n": {"type": "literal", "default": 4, "required": True},
    }


# ---------------------------------------------------------------- router with fakes


class MemTemplateDb(FakeDb):
    """In-memory stand-in for the workflow_templates_templates table (only the statements the service issues)."""

    def __init__(self) -> None:
        super().__init__()
        self.store: dict[str, dict[str, Any]] = {}

    def _rowify(self, r: dict[str, Any]) -> dict[str, Any]:
        return json.loads(json.dumps(r, default=str))

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        self.executed.append((sql, args))
        return [self._rowify(r) for r in sorted(self.store.values(), key=lambda r: r["name"])]

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        self.executed.append((sql, args))
        row = self.store.get(args[0]) if args else None
        return self._rowify(row) if row else None

    async def fetchval(self, sql: str, *args: Any) -> Any:
        self.executed.append((sql, args))
        return 1 if args and args[0] in self.store else None

    async def execute(self, sql: str, *args: Any) -> int:
        self.executed.append((sql, args))
        if sql.lstrip().startswith("INSERT INTO workflow_templates_templates"):
            tid, name, desc, params, body, user = args[0], args[1], args[2], args[3], args[4], args[5]
            self.store[tid] = {
                "id": tid,
                "name": name,
                "description": desc,
                "kind": "job",
                "parameters": params.obj,
                "body": body.obj,
                "version": 1,
                "created_by": user,
                "created_at": "2026-12-01T00:00:00+00:00",
                "updated_at": "2026-12-01T00:00:00+00:00",
            }
            return 1
        if sql.lstrip().startswith("UPDATE workflow_templates_templates"):
            name, desc, params, body, tid = args
            row = self.store[tid]
            row.update(name=name, description=desc, parameters=params.obj, body=body.obj, version=row["version"] + 1)
            return 1
        if sql.lstrip().startswith("DELETE FROM workflow_templates_templates"):
            return 1 if self.store.pop(args[0], None) else 0
        return 0

    def transaction(self) -> Any:  # type: ignore[override]
        return _Tx(self)


class _Tx:
    def __init__(self, db: MemTemplateDb) -> None:
        self.db = db

    async def __aenter__(self) -> MemTemplateDb:
        return self.db

    async def __aexit__(self, *exc: object) -> None:
        return None


class FakeJobs:
    def __init__(self) -> None:
        self.jobs: dict[str, dict[str, Any]] = {}
        self.fail_with: Exception | None = None

    async def get_job(self, job_id: Any) -> dict[str, Any] | None:
        return self.jobs.get(str(job_id))

    async def create_job(self, spec: dict[str, Any]) -> str:
        if self.fail_with:
            raise self.fail_with
        jid = f"job-{len(self.jobs) + 1}"
        self.jobs[spec["name"]] = {"id": jid, **spec}
        return jid


PARAMS = [
    {"name": "table", "type": "table", "required": True},
    {"name": "retention", "type": "string", "default": "7d"},
]
SCHEMA_ROWS = [["orders"]]


@pytest.fixture
def env() -> dict[str, Any]:
    db = MemTemplateDb()
    trino = FakeTrino()
    ctx = make_ctx(db=db, trino=trino, admins="admin")
    jobs = FakeJobs()
    ctx.registry.register("service", "jobs", jobs)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/workflow_templates")
    app.state.ctx = ctx
    return {"app": app, "db": db, "trino": trino, "jobs": jobs, "ctx": ctx}


def client(env: dict[str, Any], user: str = "admin") -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=env["app"]), base_url="http://t", headers={"X-Starkey-User": user}
    )


async def _seed_one(c: httpx.AsyncClient) -> None:
    body = {
        "id": "maint",
        "name": "Maintenance",
        "description": "d",
        "parameters": PARAMS,
        "statements": [
            {"kind": "sql", "sql": "ALTER TABLE ${table} EXECUTE optimize"},
            {
                "kind": "sql",
                "sql": "ALTER TABLE ${table} EXECUTE expire_snapshots(retention_threshold => ${retention})",
            },
        ],
    }
    r = await c.post("/api/v1/workflow_templates/templates", json=body)
    assert r.status_code == 201, r.text


async def test_crud_and_admin_guard(env: dict[str, Any]) -> None:
    async with client(env, "bob") as c:
        r = await c.post("/api/v1/workflow_templates/templates", json={"id": "x", "name": "x", "statements": []})
        assert r.status_code == 403
    async with client(env) as c:
        await _seed_one(c)
        r = await c.post(
            "/api/v1/workflow_templates/templates",
            json={"id": "maint", "name": "d", "statements": [{"sql": "SELECT 1"}]},
        )
        assert r.status_code == 409
        r = await c.post(
            "/api/v1/workflow_templates/templates",
            json={"id": "Bad Id", "name": "d", "statements": [{"sql": "SELECT 1"}]},
        )
        assert r.status_code == 422
        listing = (await c.get("/api/v1/workflow_templates/templates")).json()
        assert listing["total"] == 1 and listing["items"][0]["statements"][0]["sql"].startswith("ALTER")
        r = await c.put("/api/v1/workflow_templates/templates/maint", json={"description": "new"})
        assert r.status_code == 200 and r.json()["version"] == 2 and r.json()["description"] == "new"
        r = await c.put("/api/v1/workflow_templates/templates/maint", json={"statements": [{"sql": "SELECT ${nope}"}]})
        assert r.status_code == 422
        assert (await c.get("/api/v1/workflow_templates/templates/nope")).status_code == 404
    async with client(env, "bob") as c:
        assert (await c.delete("/api/v1/workflow_templates/templates/maint")).status_code == 403
    async with client(env) as c:
        assert (await c.delete("/api/v1/workflow_templates/templates/maint")).status_code == 204
        assert (await c.delete("/api/v1/workflow_templates/templates/maint")).status_code == 404


async def test_preview_renders_and_checks_table(env: dict[str, Any]) -> None:
    env["trino"].when("information_schema.tables", rows=SCHEMA_ROWS)
    async with client(env) as c:
        await _seed_one(c)
    async with client(env, "bob") as c:
        r = await c.post(
            "/api/v1/workflow_templates/templates/maint/preview", json={"params": {"table": "iceberg.sales.orders"}}
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["statements"][0]["sql"] == "ALTER TABLE iceberg.sales.orders EXECUTE optimize"
        assert "retention_threshold => '7d'" in body["sql"]
        assert body["params"] == {"table": "iceberg.sales.orders", "retention": "7d"}
        # the existence query ran as the caller, under the starkey-workflow_templates source
        check = [c_ for c_ in env["trino"].calls if "information_schema" in c_["sql"]][0]
        assert check["user"] == "bob" and check["source"] == "starkey-workflow_templates"
        assert "table_name = 'orders'" in check["sql"] and "table_schema = 'sales'" in check["sql"]


async def test_bad_identifiers_and_missing_table_are_422(env: dict[str, Any]) -> None:
    async with client(env) as c:
        await _seed_one(c)
        for bad in ['iceberg.sales."orders"', "iceberg.sales.orders; DROP TABLE x", "iceberg.sales.orders extra"]:
            r = await c.post("/api/v1/workflow_templates/templates/maint/preview", json={"params": {"table": bad}})
            assert r.status_code == 422, bad
        r = await c.post(
            "/api/v1/workflow_templates/templates/maint/preview", json={"params": {"table": "iceberg.sales.missing"}}
        )
        assert r.status_code == 422 and "does not exist" in r.text
        r = await c.post("/api/v1/workflow_templates/templates/maint/preview", json={"params": {}})
        assert r.status_code == 422  # table is required
        r = await c.post(
            "/api/v1/workflow_templates/templates/maint/preview",
            json={"params": {"table": "iceberg.sales.orders", "bogus": 1}},
        )
        assert r.status_code == 422


async def test_instantiate_creates_job_with_template_id(env: dict[str, Any]) -> None:
    env["trino"].when("information_schema.tables", rows=SCHEMA_ROWS)
    async with client(env) as c:
        await _seed_one(c)
    async with client(env, "bob") as c:
        r = await c.post(
            "/api/v1/workflow_templates/templates/maint/instantiate",
            json={
                "name": "orders_maint",
                "team": "growth",
                "params": {"table": "iceberg.sales.orders"},
            },
        )
        assert r.status_code == 201, r.text
        out = r.json()
        assert out["template_id"] == "maint" and out["name"] == "orders_maint"
    spec = env["jobs"].jobs["orders_maint"]
    assert spec["template_id"] == "maint" and spec["owner"] == "bob" and spec["team"] == "growth"
    assert spec["statements"][0] == {"kind": "sql", "sql": "ALTER TABLE ${table} EXECUTE optimize"}
    assert spec["params"]["table"] == {"type": "identifier", "default": "iceberg.sales.orders", "required": True}


async def test_instantiate_errors(env: dict[str, Any]) -> None:
    env["trino"].when("information_schema.tables", rows=SCHEMA_ROWS)
    async with client(env) as c:
        await _seed_one(c)
        url = "/api/v1/workflow_templates/templates/maint/instantiate"
        ok_params = {"table": "iceberg.sales.orders"}
        assert (await c.post(url, json={"params": ok_params, "name": "bad name"})).status_code == 422
        assert (await c.post(url, json={"params": ok_params})).status_code == 422
        assert (await c.post(url, json={"params": ok_params, "name": "a"})).status_code == 201
        assert (await c.post(url, json={"params": ok_params, "name": "a"})).status_code == 409
        env["jobs"].fail_with = ValueError("job spec rejected")
        assert (await c.post(url, json={"params": ok_params, "name": "b"})).status_code == 422
        assert (
            await c.post(
                "/api/v1/workflow_templates/templates/none/instantiate", json={"params": ok_params, "name": "c"}
            )
        ).status_code == 404


async def test_instantiate_without_jobs_service_is_503(env: dict[str, Any]) -> None:
    env["trino"].when("information_schema.tables", rows=SCHEMA_ROWS)
    env["ctx"].registry.unregister("service", "jobs")
    async with client(env) as c:
        await _seed_one(c)
        r = await c.post(
            "/api/v1/workflow_templates/templates/maint/instantiate",
            json={"params": {"table": "iceberg.sales.orders"}, "name": "x"},
        )
        assert r.status_code == 503
