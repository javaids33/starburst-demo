"""API and view tests on a real Postgres schema. Needs STARKEY_TEST_DATABASE_URL (skipped otherwise)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from starkey_api.features.dag_edge_inference import FEATURE
from starkey_api.features.dags import FEATURE as DAGS_FEATURE
from starkey_api.testing.db import make_ctx

pytestmark = pytest.mark.pg_features("jobs", "dags", "dag_edge_inference")


class FakeJobs:
    """Minimal registry service 'jobs': dags only needs get_job to resolve node jobs."""

    def __init__(self, names: list[str]) -> None:
        self.jobs = {n: {"id": str(uuid.uuid4()), "name": n} for n in names}

    def id(self, name: str) -> str:
        return self.jobs[name]["id"]

    def get_job(self, ref: Any) -> dict[str, Any] | None:
        for j in self.jobs.values():
            if j["id"] == str(ref) or j["name"] == ref:
                return j
        return None


@pytest.fixture
def jobs() -> FakeJobs:
    return FakeJobs(["extract", "transform", "report", "other"])


@pytest.fixture
def ctx(pg_db: Any, jobs: FakeJobs) -> Any:
    c = make_ctx(db=pg_db, admins="admin")
    c.registry.register("service", "jobs", jobs)
    return c


def client(ctx: Any, user: str = "alice") -> AsyncClient:
    app = FastAPI()
    app.state.ctx = ctx
    app.include_router(DAGS_FEATURE.router, prefix="/api/v1/dags")
    app.include_router(FEATURE.router, prefix="/api/v1/dag_edge_inference")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t", headers={"X-Starkey-User": user})


async def insert_event(
    db: Any,
    qid: str,
    job: str | None,
    seq: int,
    output: str | None = None,
    inputs: list[str] | None = None,
    *,
    internal: bool = False,
    age_days: float = 0,
    state: str = "FINISHED",
) -> None:
    tags = ["starkey", "feature:jobs"] + ([f"job:{job}"] if job else [])
    await db.execute(
        "INSERT INTO query_events (query_id, state, query_type, source, client_tags, internal, output_table, "
        "input_tables, end_time, completed_seq) VALUES (%s, %s, 'INSERT', 'starkey-jobs', %s, %s, %s, %s, "
        "now() - make_interval(secs => %s), %s)",
        qid,
        state,
        tags,
        internal,
        output,
        inputs or [],
        age_days * 86400,
        seq,
    )


async def make_dag(c: Any, name: str, nodes: list[tuple[str, str]], edge_pairs: list[tuple[str, str]]) -> str:
    body = {
        "name": name,
        "nodes": [{"key": k, "job_id": j} for k, j in nodes],
        "edges": [{"from": a, "to": b} for a, b in edge_pairs],
    }
    async with client(c) as cl:
        r = await cl.post("/api/v1/dags/dags", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_view_reads_writes_jobs_only_in_window(pg_db: Any, jobs: FakeJobs) -> None:
    ex, tr = jobs.id("extract"), jobs.id("transform")
    await insert_event(pg_db, "q1", ex, 1, output="iceberg.s.raw")
    await insert_event(pg_db, "q2", tr, 2, inputs=["iceberg.s.raw"], output="iceberg.s.clean")
    await insert_event(pg_db, "q3", tr, 3, inputs=["iceberg.s.raw"], internal=True)  # internal: excluded
    await insert_event(pg_db, "q4", tr, 4, inputs=["iceberg.s.raw"], age_days=31)  # too old: excluded
    await insert_event(pg_db, "q5", None, 5, output="iceberg.s.untagged")  # not a job: excluded
    rows = await pg_db.fetch(
        "SELECT job_id, fqn, direction, query_id FROM dag_edge_inference_job_io ORDER BY query_id, direction"
    )
    got = {(r["job_id"], r["fqn"], r["direction"]) for r in rows}
    assert got == {
        (ex, "iceberg.s.raw", "write"),
        (tr, "iceberg.s.clean", "write"),
        (tr, "iceberg.s.raw", "read"),
    }


async def test_suggestions_accept_and_dismiss(pg_db: Any, ctx: Any, jobs: FakeJobs) -> None:
    ex, tr, rep = jobs.id("extract"), jobs.id("transform"), jobs.id("report")
    await insert_event(pg_db, "w1", ex, 1, output="iceberg.s.raw")
    await insert_event(pg_db, "r1", tr, 2, inputs=["iceberg.s.raw"], output="iceberg.s.clean")
    await insert_event(pg_db, "r2", tr, 3, inputs=["iceberg.s.raw"], output="iceberg.s.clean2")
    await insert_event(pg_db, "w2", tr, 4, output="iceberg.s.clean")
    await insert_event(pg_db, "r3", rep, 5, inputs=["iceberg.s.clean"])

    dag = await make_dag(ctx, "etl", [("ext", ex), ("tr", tr), ("rep", rep)], [])
    async with client(ctx) as cl:
        s = (await cl.get("/api/v1/dag_edge_inference/suggestions", params={"dag_id": dag})).json()
        assert s["total"] == 2, s
        got = {(i["from"], i["to"]) for i in s["items"]}
        assert got == {("ext", "tr"), ("tr", "rep")}
        assert all(i["dag_id"] == dag for i in s["items"])

        # dismissed suggestion does not come back
        r = await cl.post("/api/v1/dag_edge_inference/dismiss", json={"dag_id": dag, "from": "tr", "to": "rep"})
        assert r.status_code == 200, r.text
        s = (await cl.get("/api/v1/dag_edge_inference/suggestions", params={"dag_id": dag})).json()
        assert [(i["from"], i["to"]) for i in s["items"]] == [("ext", "tr")]

        # accept creates a new DAG version with the edge
        r = await cl.post("/api/v1/dag_edge_inference/accept", json={"dag_id": dag, "from": "ext", "to": "tr"})
        assert r.status_code == 200, r.text
        assert r.json()["version"] == 2
        vs = (await cl.get(f"/api/v1/dags/dags/{dag}/versions")).json()
        assert [v["version"] for v in vs["items"]] == [2, 1]
        assert {"from": "ext", "to": "tr"} in vs["items"][0]["edges"]
        assert vs["items"][1]["edges"] == []

        # now ordered, so nothing is suggested and a repeat accept is a conflict
        s = (await cl.get("/api/v1/dag_edge_inference/suggestions/", params={"dag_id": dag})).json()
        assert s["total"] == 0
        r = await cl.post("/api/v1/dag_edge_inference/accept", json={"dag_id": dag, "from": "ext", "to": "tr"})
        assert r.status_code == 409


async def test_accept_rejects_cycles_and_unknown_nodes(pg_db: Any, ctx: Any, jobs: FakeJobs) -> None:
    ex, tr = jobs.id("extract"), jobs.id("transform")
    await insert_event(pg_db, "w1", ex, 1, output="iceberg.s.raw")
    await insert_event(pg_db, "r1", tr, 2, inputs=["iceberg.s.raw"])
    dag = await make_dag(ctx, "cyc", [("ext", ex), ("tr", tr)], [("tr", "ext")])
    async with client(ctx) as cl:
        # ext -> tr would close the cycle tr -> ext -> tr
        r = await cl.post("/api/v1/dag_edge_inference/accept", json={"dag_id": dag, "from": "ext", "to": "tr"})
        assert r.status_code == 422, r.text
        # the cycle-creating pair is not suggested either
        s = (await cl.get("/api/v1/dag_edge_inference/suggestions", params={"dag_id": dag})).json()
        assert s["total"] == 0
        r = await cl.post("/api/v1/dag_edge_inference/accept", json={"dag_id": dag, "from": "ext", "to": "nope"})
        assert r.status_code == 422
        r = await cl.get("/api/v1/dag_edge_inference/suggestions", params={"dag_id": str(uuid.uuid4())})
        assert r.status_code == 404
        r = await cl.get("/api/v1/dag_edge_inference/suggestions", params={"dag_id": "not-a-uuid"})
        assert r.status_code == 404
