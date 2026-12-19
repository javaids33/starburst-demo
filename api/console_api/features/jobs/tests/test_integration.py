"""Against the live shared stack (Trino + Postgres). Scratch schema iceberg.scratch_jobs_api is dropped afterwards."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest

from console_api.core.trino import TrinoClient
from console_api.features.jobs import engine, service
from console_api.testing.db import assert_run_finished_once, make_ctx

from .conftest import sql_job

pytestmark = [pytest.mark.integration, pytest.mark.pg_features("jobs")]

SCHEMA = "scratch_jobs_api"


@pytest.fixture
async def live(pg_db: Any, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Any]:
    monkeypatch.setattr(engine, "EVENTS_WAIT_S", 0.0)
    trino = TrinoClient("http://localhost:8080")
    ctx = make_ctx(db=pg_db, trino=trino)
    await trino.execute(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}", user="console", source="console-jobs-test")
    try:
        yield ctx
    finally:
        for t in ("t_out", "t_copy"):
            await trino.execute(f"DROP TABLE IF EXISTS iceberg.{SCHEMA}.{t}", user="console")
        await trino.execute(f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}", user="console")
        await trino.aclose()


async def _drain(ctx: Any) -> None:
    tasks: set[asyncio.Task[Any]] = set()
    await engine.tick(ctx, tasks)
    if tasks:
        await asyncio.wait_for(asyncio.gather(*tasks), 120)


async def test_two_statement_job_on_real_trino(live: Any) -> None:
    spec = sql_job(
        "live2",
        "SET SESSION query_max_run_time = '10m'",
        "CREATE TABLE t_out AS SELECT * FROM tpch.tiny.nation",
        "INSERT INTO t_out SELECT * FROM tpch.tiny.nation",
        schema_name=SCHEMA,
    )
    jid = await service.create_job(live, spec)
    rid = await service.enqueue_run(live, jid, "manual", {}, "console")
    await _drain(live)
    run = await service.get_run(live, rid)
    assert run["state"] == "succeeded", run
    assert all(s["trino_query_id"] for s in run["statements"])
    assert run["statements"][1]["rows"] == 25 and run["statements"][2]["rows"] == 25
    assert run["outputs"] == [f"iceberg.{SCHEMA}.t_out"]
    assert_run_finished_once(live.bus, rid)
    # SET SESSION carried: the second statement's query ran with the property
    qid = run["statements"][1]["trino_query_id"]
    info = await live.trino.rest_get(f"/v1/query/{qid}")
    assert info["session"]["source"] == "console-jobs"
    assert info["session"]["systemProperties"].get("query_max_run_time") == "10m"
    assert any(t.startswith("run:") for t in info["session"]["clientTags"])


async def test_cancel_long_query_on_real_trino(live: Any) -> None:
    slow = "SELECT count(*) FROM tpch.sf100.lineitem l1, tpch.sf100.orders"
    jid = await service.create_job(live, sql_job("livecancel", slow, retries=0))
    rid = await service.enqueue_run(live, jid, "manual", {}, "console")
    tasks: set[asyncio.Task[Any]] = set()
    await engine.tick(live, tasks)
    for _ in range(100):
        await asyncio.sleep(0.1)
        act = engine._ACTIVE.get(rid)
        if act and act.query_id:
            break
    assert await engine.cancel_run(live, rid) == "cancelled"
    await asyncio.wait_for(asyncio.gather(*tasks), 30)
    assert (await service.get_run(live, rid))["state"] == "cancelled"
    assert_run_finished_once(live.bus, rid)
    info = await live.trino.rest_get(f"/v1/query/{act.query_id}")
    assert info["state"] in ("FAILED", "FINISHED")
