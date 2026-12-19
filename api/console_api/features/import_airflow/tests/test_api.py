"""Router + apply tests with an in-memory fake of the jobs/dags/schedules surface."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from console_api.features.import_airflow import service
from console_api.features.import_airflow.router import router
from console_api.testing.db import FakeDb, make_ctx

SRC = b'''
with DAG("etl", schedule="0 3 * * *") as dag:
    a = TrinoOperator(task_id="a", sql="SELECT 1")
    b = TrinoOperator(task_id="b", sql="SELECT 2")
    c = PythonOperator(task_id="c", python_callable=f)
    a >> b >> c
'''


class FakeJobs:
    def __init__(self) -> None:
        self.jobs: dict[str, dict[str, Any]] = {}

    def get_job(self, ref: Any) -> dict[str, Any] | None:
        return self.jobs.get(str(ref)) or next((j for j in self.jobs.values() if j["id"] == str(ref)), None)

    def create_job(self, spec: dict[str, Any]) -> str:
        jid = str(uuid.uuid4())
        self.jobs[spec["name"]] = {"id": jid, **spec}
        return jid


class FakeSchedules:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def upsert_for_target(self, tt: str, tid: str, cron: str, **opts: Any) -> dict[str, Any]:
        self.calls.append((tt, tid, cron, opts))
        return {"id": uuid.uuid4()}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    from console_api.features.dags import service as dags_service

    created: list[dict[str, Any]] = []
    existing: set[str] = set()

    async def get_dag(db: Any, ref: Any) -> Any:
        return {"id": "x"} if ref in existing else None

    async def create_dag(ctx: Any, spec: dict[str, Any], created_by: str | None = None) -> str:
        created.append(spec)
        existing.add(spec["name"])
        return str(uuid.uuid4())

    monkeypatch.setattr(dags_service, "get_dag", get_dag)
    monkeypatch.setattr(dags_service, "create_dag", create_dag)
    ctx = make_ctx(db=FakeDb(), admins="admin")
    jobs, scheds = FakeJobs(), FakeSchedules()
    ctx.registry.register("service", "jobs", jobs)
    ctx.registry.register("service", "schedules", scheds)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/import_airflow")
    app.state.ctx = ctx
    return {"app": app, "ctx": ctx, "jobs": jobs, "scheds": scheds, "dags": created, "existing": existing}


def client(env: dict[str, Any]) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=env["app"]), base_url="http://t", headers={"X-Console-User": "alice"}
    )


async def test_preview_then_apply_creates_jobs_dag_schedule(env: dict[str, Any]) -> None:
    async with client(env) as c:
        r = await c.post("/api/v1/import_airflow/preview", files=[("files", ("etl.py", SRC, "text/x-python"))])
        assert r.status_code == 200, r.text
        pv = r.json()
        assert pv["summary"]["jobs"] == 3 and pv["summary"]["edges"] == 2 and pv["summary"]["stubs"] == 1
        r = await c.post("/api/v1/import_airflow/apply", json={"dags": pv["dags"], "team": "data"})
        assert r.status_code == 201, r.text
        out = r.json()
    assert out["jobs"] == 3 and out["schedules"] == 1
    assert set(env["jobs"].jobs) == {"etl__a", "etl__b", "etl__c"}
    spec = env["dags"][0]
    assert spec["name"] == "etl" and len(spec["nodes"]) == 3 and spec["edges"] == [
        {"from": "a", "to": "b"}, {"from": "b", "to": "c"}]
    tt, _tid, cron, opts = env["scheds"].calls[0]
    assert (tt, cron) == ("dag", "0 3 * * *") and opts["target_name"] == "etl"
    ins = env["ctx"].db.calls("INSERT INTO import_airflow_batches")
    assert len(ins) == 1
    assert env["jobs"].jobs["etl__c"]["labels"]["stub"] == "true"


async def test_apply_conflict_creates_nothing(env: dict[str, Any]) -> None:
    env["existing"].add("etl")
    async with client(env) as c:
        pv = (await c.post("/api/v1/import_airflow/preview", files=[("files", ("etl.py", SRC))])).json()
        r = await c.post("/api/v1/import_airflow/apply", json={"dags": pv["dags"]})
    assert r.status_code == 409 and not env["jobs"].jobs


async def test_apply_validation_and_prefix(env: dict[str, Any]) -> None:
    async with client(env) as c:
        pv = (await c.post("/api/v1/import_airflow/preview", files=[("files", ("etl.py", SRC))])).json()
        assert (await c.post("/api/v1/import_airflow/apply", json={"dags": []})).status_code == 422
        bad = json.loads(json.dumps(pv["dags"]))
        bad[0]["edges"].append({"from": "a", "to": "zzz"})
        assert (await c.post("/api/v1/import_airflow/apply", json={"dags": bad})).status_code == 422
        r = await c.post("/api/v1/import_airflow/apply", json={"dags": pv["dags"], "name_prefix": "imp_"})
        assert r.status_code == 201
    assert "imp_etl__a" in env["jobs"].jobs and env["dags"][0]["name"] == "imp_etl"


async def test_preview_requires_files(env: dict[str, Any]) -> None:
    async with client(env) as c:
        r = await c.post("/api/v1/import_airflow/preview")
    assert r.status_code == 422


def test_validate_dags_rejects_duplicates() -> None:
    d = {"name": "x", "jobs": [{"task_id": "a", "name": "j", "statements": [{"kind": "sql", "sql": "SELECT 1"}]}]}
    with pytest.raises(service.ImportError_):
        service.validate_dags([d, d])
