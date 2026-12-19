"""Router contract tests with an in-memory batch store and fake jobs/dags services."""

from __future__ import annotations

import io
import re
import zipfile
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from console_api.features.import_sql.router import router
from console_api.testing.db import make_ctx

A = "CREATE TABLE iceberg.s.x AS SELECT id FROM iceberg.raw.events"
B = "INSERT INTO iceberg.s.y SELECT * FROM iceberg.s.x"


class MemDb:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    async def execute(self, sql: str, *args: Any) -> int:
        if sql.lstrip().startswith("INSERT"):
            bid, src, proposal, user = args
            prop = proposal.obj if hasattr(proposal, "obj") else proposal
            self.rows[str(bid)] = {
                "id": bid, "source_name": src, "proposal": prop, "applied": False, "created_by": user,
            }
        elif "applied = false" in sql:
            self.rows[str(args[0])]["applied"] = False
        return 1

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        row = self.rows.get(str(args[0]))
        if row is None:
            return None
        if sql.lstrip().startswith("UPDATE"):
            if row["applied"]:
                return None
            row["applied"] = True
            return {"id": row["id"]}
        return dict(row)


class FakeJobs:
    def __init__(self) -> None:
        self.jobs: dict[str, dict[str, Any]] = {}

    async def get_job(self, ref: Any) -> dict[str, Any] | None:
        return self.jobs.get(str(ref))

    async def create_job(self, spec: dict[str, Any]) -> str:
        self.jobs[spec["name"]] = {"id": f"j{len(self.jobs) + 1}", **spec}
        return self.jobs[spec["name"]]["id"]


class FakeDags:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[dict[str, Any]], list[dict[str, Any]], str]] = []

    async def create_or_replace_generated(self, name: str, nodes: Any, edges: Any, generated_by: str) -> str:
        self.calls.append((name, nodes, edges, generated_by))
        return "dag-1"


@pytest.fixture
def env() -> dict[str, Any]:
    db = MemDb()
    ctx = make_ctx(db=db)
    jobs, dags = FakeJobs(), FakeDags()
    ctx.registry.register("service", "jobs", jobs)
    ctx.registry.register("service", "dags", dags)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/import_sql")
    app.state.ctx = ctx
    return {"app": app, "db": db, "jobs": jobs, "dags": dags}


def client(env: dict[str, Any]) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=env["app"]), base_url="http://t", headers={"X-Console-User": "ana"}
    )


FILES = [{"path": "a.sql", "sql": A}, {"path": "b.sql", "sql": B}]


async def test_preview_json_then_apply_then_409(env: dict[str, Any]) -> None:
    async with client(env) as c:
        r = await c.post("/api/v1/import_sql/preview", json=FILES)
        assert r.status_code == 200, r.text
        prev = r.json()
        assert re.match(r"^[0-9a-f-]{36}$", prev["batch_id"])
        assert [(e["from"], e["to"]) for e in prev["edges"]] == [("a", "b")]
        assert [j["name"] for j in prev["jobs"]] == ["a", "b"]

        r = await c.post("/api/v1/import_sql/apply", json={"batch_id": prev["batch_id"], "renames": {"a": "load_x"}})
        assert r.status_code == 201, r.text
        out = r.json()
        assert [j["name"] for j in out["jobs"]] == ["load_x", "b"]
        assert out["dag"]["id"] == "dag-1"
        name, nodes, edges, by = env["dags"].calls[0]
        assert edges == [{"from": "load_x", "to": "b"}] and by == "import_sql"
        assert {n["key"] for n in nodes} == {"load_x", "b"}
        assert env["jobs"].jobs["load_x"]["owner"] == "ana"

        again = await c.post("/api/v1/import_sql/apply", json={"batch_id": prev["batch_id"]})
        assert again.status_code == 409


async def test_preview_zip_and_defaults(env: dict[str, Any]) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("m/a.sql", "CREATE TABLE x AS SELECT 1 AS id")
        z.writestr("m/b.sql", "SELECT * FROM x")
    async with client(env) as c:
        r = await c.post(
            "/api/v1/import_sql/preview",
            files={"file": ("models.zip", buf.getvalue(), "application/zip")},
            data={"default_catalog": "iceberg", "default_schema": "scratch"},
        )
        assert r.status_code == 200, r.text
        assert [(e["from"], e["to"]) for e in r.json()["edges"]] == [("m_a", "m_b")]
        assert r.json()["source_name"] == "models.zip"


async def test_error_cases(env: dict[str, Any]) -> None:
    async with client(env) as c:
        assert (await c.post("/api/v1/import_sql/preview", json=[])).status_code == 422
        assert (await c.post("/api/v1/import_sql/apply", json={})).status_code == 422
        assert (await c.post("/api/v1/import_sql/apply", json={"batch_id": "nope"})).status_code == 404
        prev = (await c.post("/api/v1/import_sql/preview", json=FILES)).json()
        bad = await c.post("/api/v1/import_sql/apply", json={"batch_id": prev["batch_id"], "renames": {"a": "b"}})
        assert bad.status_code == 422  # duplicate names after rename
        env["jobs"].jobs["a"] = {"id": "x"}
        clash = await c.post("/api/v1/import_sql/apply", json={"batch_id": prev["batch_id"]})
        assert clash.status_code == 409
        env["jobs"].jobs.pop("a")
        ok = await c.post("/api/v1/import_sql/apply", json={"batch_id": prev["batch_id"]})
        assert ok.status_code == 201  # failed attempts did not consume the batch


class FakeRbac:
    async def check_writes(self, team: str | None, statements: list[Any]) -> list[str]:
        return ["iceberg.s.x"] if team == "locked" else []


async def test_apply_respects_team_write_grants(env: dict[str, Any]) -> None:
    env["app"].state.ctx.registry.register("service", "workflow_rbac", FakeRbac())
    async with client(env) as c:
        prev = (await c.post("/api/v1/import_sql/preview", json=FILES)).json()
        r = await c.post("/api/v1/import_sql/apply", json={"batch_id": prev["batch_id"], "team": "locked"})
        assert r.status_code == 422 and "grants" in r.text
        assert env["jobs"].jobs == {}
        r = await c.post("/api/v1/import_sql/apply", json={"batch_id": prev["batch_id"], "team": "open"})
        assert r.status_code == 201, r.text
