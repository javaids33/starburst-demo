"""Integration: src_pg (Trino postgres connector) -> iceberg.scratch_repl_jobs on the shared stack.

Uses its own source table src_pg.public.test_repl_jobs_orders (created and dropped here), so the traffic
generator does not need pausing.
"""

from __future__ import annotations

import os
from typing import Any

import pytest

from console_api.core.trino import TrinoClient
from console_api.features.repl_jobs import engine, service
from console_api.testing.db import make_ctx

pytestmark = [pytest.mark.integration, pytest.mark.pg_features("repl_jobs")]

SRC = "src_pg.public.test_repl_jobs_orders"
SCHEMA = "iceberg.scratch_repl_jobs"
JOB = {"name": "it_orders", "source_catalog": "src_pg", "src_schema": "public", "src_table": "test_repl_jobs_orders",
       "target_schema": "scratch_repl_jobs", "target_table": "orders", "mode": "incremental",
       "pk_columns": ["order_id"], "cursor_column": "updated_at"}


async def _q(trino: TrinoClient, sql: str) -> list[list[Any]]:
    res = await trino.execute(sql, user="console", source="console-internal")
    assert res.error is None, f"{sql}: {res.error}"
    return res.rows


@pytest.fixture
async def real(pg_db: Any) -> Any:
    trino = TrinoClient(os.environ.get("CONSOLE_TEST_TRINO_URL", "http://localhost:8080"))
    await _q(trino, f"DROP TABLE IF EXISTS {SRC}")
    await _q(trino, f"DROP TABLE IF EXISTS {SCHEMA}.orders")
    await _q(trino, f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    await _q(trino, f"CREATE TABLE {SRC} AS SELECT order_id, status, total_cents, updated_at "
                    "FROM src_pg.public.orders WHERE order_id <= 100")
    ctx = make_ctx(db=pg_db, trino=trino)
    try:
        yield ctx, trino
    finally:
        for t in (f"{SRC}", f"{SCHEMA}.orders", f"{SCHEMA}.orders__staging"):
            await trino.execute(f"DROP TABLE IF EXISTS {t}", user="console", source="console-internal")
        await trino.execute(f"DROP SCHEMA IF EXISTS {SCHEMA}", user="console", source="console-internal")
        await trino.aclose()


async def _counts(trino: TrinoClient) -> tuple[int, int]:
    s = (await _q(trino, f"SELECT count(*) FROM {SRC}"))[0][0]
    t = (await _q(trino, f"SELECT count(*) FROM {SCHEMA}.orders"))[0][0]
    return int(s), int(t)


async def test_incremental_replication(real: Any) -> None:
    ctx, trino = real
    job = await service.create(ctx, JOB)
    r1 = await engine.run_job(ctx, job["id"])
    assert r1["status"] == "succeeded", r1["error"]
    assert r1["rows_read"] == 100
    assert await _counts(trino) == (100, 100)
    wm1 = (await service.get(ctx, job["id"]))["watermark"]
    assert wm1

    # rerun with no changes: nothing written, watermark kept
    r2 = await engine.run_job(ctx, job["id"])
    assert r2["status"] == "succeeded" and r2["rows_written"] == 0
    assert (await service.get(ctx, job["id"]))["watermark"] == wm1

    # inserts and updates
    await _q(trino, f"INSERT INTO {SRC} SELECT order_id + 1000, status, total_cents, now() "
                    "FROM src_pg.public.orders WHERE order_id <= 5")
    await _q(trino, f"UPDATE {SRC} SET status = 'repl_changed', updated_at = now() WHERE order_id IN (1, 2)")
    r3 = await engine.run_job(ctx, job["id"])
    assert r3["status"] == "succeeded", r3["error"]
    assert r3["rows_read"] == 7
    assert await _counts(trino) == (105, 105)
    changed = await _q(trino, f"SELECT count(*) FROM {SCHEMA}.orders WHERE status = 'repl_changed'")
    assert changed[0][0] == 2
    assert (await service.get(ctx, job["id"]))["watermark"] > wm1


async def test_full_replication(real: Any) -> None:
    ctx, trino = real
    job = await service.create(ctx, {**JOB, "name": "it_full", "mode": "full", "pk_columns": [],
                                     "cursor_column": None})
    r = await engine.run_job(ctx, job["id"])
    assert r["status"] == "succeeded", r["error"]
    assert await _counts(trino) == (100, 100)
    r = await engine.run_job(ctx, job["id"])
    assert r["status"] == "succeeded" and await _counts(trino) == (100, 100)
    left = await _q(trino, "SELECT count(*) FROM iceberg.information_schema.tables "
                           "WHERE table_schema = 'scratch_repl_jobs' AND table_name = 'orders__staging'")
    assert left[0][0] == 0
