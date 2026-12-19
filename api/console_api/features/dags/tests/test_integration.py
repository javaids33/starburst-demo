"""Live stack: real jobs engine + Trino. Scratch schema iceberg.scratch_dags is dropped afterwards."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest

from console_api.core.trino import TrinoClient
from console_api.features.dags import engine as dengine
from console_api.features.dags import service as dservice
from console_api.features.dags.registry_api import DagsService  # noqa: F401
from console_api.features.jobs import engine as jengine
from console_api.features.jobs import service as jservice
from console_api.features.jobs.registry_api import JobsService
from console_api.testing.db import assert_run_finished_once, make_ctx

pytestmark = [pytest.mark.integration, pytest.mark.pg_features("jobs", "dags")]

SCHEMA = "scratch_dags"


@pytest.fixture
async def live(pg_db: Any, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Any]:
    monkeypatch.setattr(jengine, "EVENTS_WAIT_S", 0.0)
    trino = TrinoClient("http://localhost:8080")
    ctx = make_ctx(db=pg_db, trino=trino)
    ctx.registry.register("service", "jobs", JobsService(ctx))
    await trino.execute(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}", user="console", source="console-dags-test")
    try:
        yield ctx
    finally:
        for t in ("t1", "t2", "t3"):
            await trino.execute(f"DROP TABLE IF EXISTS iceberg.{SCHEMA}.{t}", user="console")
        await trino.execute(f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}", user="console")
        await trino.aclose()


async def _pump(ctx: Any, rid: str) -> str:
    """Alternate dag ticks and job-engine drains until the dag run is terminal."""
    for _ in range(60):
        await dengine.tick(ctx)
        state = await ctx.db.fetchval("SELECT state FROM dags_runs WHERE id = %s", rid)
        if state != "running":
            return state
        tasks: set[asyncio.Task[Any]] = set()
        await jengine.tick(ctx, tasks)
        if tasks:
            await asyncio.wait_for(asyncio.gather(*tasks), 120)
    raise AssertionError("dag run did not finish")


async def test_three_node_ctas_dag_runs_in_order(live: Any) -> None:
    sqls = {
        "t1": "CREATE TABLE t1 AS SELECT * FROM tpch.tiny.nation",
        "t2": "CREATE TABLE t2 AS SELECT * FROM t1",
        "t3": "CREATE TABLE t3 AS SELECT * FROM t2",
    }
    for n, sql in sqls.items():
        await jservice.create_job(live, {
            "name": f"dags_it_{n}", "statements": [{"kind": "sql", "sql": sql}],
            "catalog": "iceberg", "schema_name": SCHEMA, "retries": 0,
        })
    did = await dservice.create_dag(live, {
        "name": "dags_it",
        "nodes": [{"key": n, "job_name": f"dags_it_{n}"} for n in sqls],
        "edges": [{"from": "t1", "to": "t2"}, {"from": "t2", "to": "t3"}],
    })
    rid = await dservice.start_run(live, did, "manual", {}, "console")
    assert await _pump(live, rid) == "succeeded"
    rows = await live.db.fetch(
        "SELECT n.node_key, jr.started_at, jr.finished_at FROM dags_node_runs n "
        "JOIN jobs_runs jr ON jr.id::text = n.job_run_id WHERE n.dag_run_id = %s ORDER BY jr.started_at", rid)
    assert [r["node_key"] for r in rows] == ["t1", "t2", "t3"]
    assert rows[0]["finished_at"] <= rows[1]["started_at"] and rows[1]["finished_at"] <= rows[2]["started_at"]
    done = assert_run_finished_once(live.bus, rid)
    assert done["outputs"] == [f"iceberg.{SCHEMA}.{t}" for t in ("t1", "t2", "t3")]
    tags = await live.db.fetchval("SELECT extra_tags FROM jobs_runs WHERE id::text = %s", rows and
                                  (await live.db.fetchval("SELECT job_run_id FROM dags_node_runs "
                                                          "WHERE dag_run_id = %s AND node_key = 't1'", rid)))
    assert f"dagrun:{rid}" in tags
    _ = jservice  # keep import used
