"""Integration: src-postgres -> Debezium (Kafka Connect) -> Redpanda topic -> Trino kafka catalog -> Iceberg MERGE.

Needs the shared stack (Trino :8080, Postgres :5433 via CONSOLE_TEST_DATABASE_URL, src-postgres :5434) plus a
Kafka Connect + Redpanda pair: the `cdc` profile, or scratch containers. Point the test at them with
  CONSOLE_TEST_CDC_CONNECT_URL   Connect REST as seen from the test process   (default http://localhost:8083)
  CONSOLE_TEST_CDC_KAFKA_NODES   bootstrap servers as seen from Trino          (default redpanda:9092)
The test skips when Connect is unreachable. It uses its own source table public.test_repl_cdc_orders, topic
itest_repl_cdc_<random>.public.test_repl_cdc_orders (left in Kafka),
catalog scratch_repl_cdc_it and iceberg.scratch_repl_cdc, and removes
all of them (plus the connector, replication slot and publication) afterwards.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import os
import secrets
import time
from typing import Any

import httpx
import pytest

from console_api.core.trino import TrinoClient
from console_api.features.repl_cdc import config, connect, engine, service, worker
from console_api.testing.db import assert_run_finished_once, make_ctx

pytestmark = [pytest.mark.integration, pytest.mark.pg_features("catalogs_admin", "repl_cdc")]

CONNECT_URL = os.environ.get("CONSOLE_TEST_CDC_CONNECT_URL", "http://localhost:8083")
KAFKA_NODES = os.environ.get("CONSOLE_TEST_CDC_KAFKA_NODES", "redpanda:9092")
SRC_DSN = os.environ.get("CONSOLE_TEST_CDC_SOURCE_DSN", "postgresql://console:console@localhost:5434/shop")
CATALOG = "scratch_repl_cdc_it"
SCHEMA = "iceberg.scratch_repl_cdc"
TARGET = f"{SCHEMA}.orders"
TOPIC = f"itest_repl_cdc_{secrets.token_hex(3)}.public.test_repl_cdc_orders"  # fresh topic per run
SRC_TABLE = "public.test_repl_cdc_orders"


def _connect_up() -> bool:
    try:
        return httpx.get(f"{CONNECT_URL}/connectors", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


async def _q(trino: TrinoClient, sql: str) -> list[list[Any]]:
    res = await trino.execute(sql, user="console", source="console-internal")
    assert res.error is None, f"{sql}: {res.error}"
    return res.rows


async def _src(sql: str, *args: Any) -> None:
    import psycopg

    async with await psycopg.AsyncConnection.connect(SRC_DSN, autocommit=True) as conn:
        await conn.execute(sql, args or None)


async def _src_rows() -> list[tuple[Any, ...]]:
    import psycopg

    async with await psycopg.AsyncConnection.connect(SRC_DSN, autocommit=True) as conn:
        cur = await conn.execute(f"SELECT id, status, total::text, paid, due::text FROM {SRC_TABLE} ORDER BY id")
        return [tuple(r) for r in await cur.fetchall()]


async def _target_rows(trino: TrinoClient) -> list[tuple[Any, ...]]:
    res = await trino.execute(f"SELECT id, status, CAST(total AS varchar), paid, CAST(due AS varchar) FROM {TARGET} "
                              "ORDER BY id", user="console", source="console-internal")
    if res.error and res.error.error_name in ("SCHEMA_NOT_FOUND", "TABLE_NOT_FOUND"):
        return []  # the worker has not created the target yet
    assert res.error is None, res.error
    return [tuple(r) for r in res.rows]


async def _wait_converged(trino: TrinoClient, timeout_s: float, tick: Any = None) -> float:
    t0 = time.monotonic()
    want: list[tuple[Any, ...]] = []
    got: list[tuple[Any, ...]] = []
    while time.monotonic() - t0 < timeout_s:
        if tick is not None:
            await tick()
        want = await _src_rows()
        got = await _target_rows(trino)
        if want == got:
            return time.monotonic() - t0
        await asyncio.sleep(1.0)
    raise AssertionError(f"target did not converge in {timeout_s}s:\nsource={want}\ntarget={got}")


@pytest.fixture
async def real(pg_db: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    if not _connect_up():
        pytest.skip(f"Kafka Connect not reachable at {CONNECT_URL} (enable the cdc profile)")
    from console_api.features.catalogs_admin.service import CatalogsAdminService

    monkeypatch.setenv("CONSOLE_CDC_CONNECT_URL", CONNECT_URL)
    monkeypatch.setenv("CONSOLE_CDC_KAFKA_NODES", KAFKA_NODES)
    monkeypatch.setenv("CONSOLE_CDC_KAFKA_CATALOG", CATALOG)
    monkeypatch.setenv("CONSOLE_CDC_POLL_S", "10")
    cfg = config.load()
    trino = TrinoClient(os.environ.get("CONSOLE_TEST_TRINO_URL", "http://localhost:8080"))
    ctx = make_ctx(db=pg_db, trino=trino)
    ctx.registry.register("service", "catalogs_admin", CatalogsAdminService(ctx))
    await _src(f"DROP TABLE IF EXISTS {SRC_TABLE}")
    await _src(f"CREATE TABLE {SRC_TABLE} (id int PRIMARY KEY, status text NOT NULL, total numeric(10,2), "
               "paid boolean, due date, updated_at timestamptz NOT NULL DEFAULT now())")
    await _src(f"INSERT INTO {SRC_TABLE} (id, status, total, paid, due) VALUES "
               "(1, 'new', 10.50, false, '2026-01-01'), (2, 'new', 20.00, true, '2026-02-01'), "
               "(3, 'o''brien', 30.25, NULL, NULL)")
    await trino.execute(f"DROP TABLE IF EXISTS {TARGET}", source="console-internal")
    job_box: dict[str, Any] = {}
    try:
        yield ctx, trino, cfg, job_box
    finally:
        engine._setup_ok.clear()
        engine._columns.clear()
        engine._backoff.clear()
        job = job_box.get("job")
        if job is not None:
            job = await service.get(ctx, job["id"]) or job
            host_cfg = dataclasses.replace(cfg, source_host="localhost", source_port=5434)
            with contextlib.suppress(Exception):
                await connect.delete(cfg, job.get("connector_name") or connect.connector_name(job))
            await connect.drop_slot(host_cfg, connect.slot_name(job), attempts=20)
        with contextlib.suppress(Exception):
            await _src(f"DROP TABLE IF EXISTS {SRC_TABLE}")
        await trino.execute(f"DROP TABLE IF EXISTS {TARGET}", source="console-internal")
        await trino.execute(f"DROP SCHEMA IF EXISTS {SCHEMA}", source="console-internal")
        svc = ctx.registry.service("catalogs_admin")
        with contextlib.suppress(Exception):
            await svc.delete(CATALOG, CATALOG, "test")
        await trino.execute(f"DROP CATALOG IF EXISTS {CATALOG}", source="console-internal")
        await trino.aclose()


async def test_cdc_end_to_end(real: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, trino, cfg, box = real
    job = await service.create(ctx, {"name": "it_cdc_orders", "source_table": f"src_pg.{SRC_TABLE}",
                                     "topic": TOPIC, "target_fqn": TARGET, "pk_columns": ["id"]})
    box["job"] = job

    # 1. snapshot (op 'r') through the real worker loop
    w = asyncio.create_task(worker.run(ctx))
    try:
        await _wait_converged(trino, 90)
        # 2. insert / update / delete appear within 30s (10s poll)
        t0 = time.monotonic()
        await _src(f"INSERT INTO {SRC_TABLE} (id, status, total, paid, due) VALUES (4, 'new', 1.01, true, "
                   "'2026-03-01')")
        await _src(f"UPDATE {SRC_TABLE} SET status = 'shipped', total = 99.99 WHERE id = 1")
        await _src(f"DELETE FROM {SRC_TABLE} WHERE id = 2")
        await _wait_converged(trino, 40)
        elapsed = time.monotonic() - t0
        print(f"insert/update/delete visible in Iceberg after {elapsed:.1f}s")
        assert elapsed < 30
    finally:
        w.cancel()  # worker "restart"
        with contextlib.suppress(asyncio.CancelledError):
            await w

    # the topic table is queryable through the kafka catalog
    n = await _q(trino, f'SELECT count(*), count_if(_message IS NOT NULL) FROM {CATALOG}."default"."{TOPIC}"')
    assert n[0][0] >= 6 and n[0][0] == n[0][1]

    # 3. crash after the Iceberg commit but before the offsets are stored: the window replays, no duplicates
    before = await service.get_offsets(ctx, job["id"])
    await _src(f"UPDATE {SRC_TABLE} SET status = 'crash-window' WHERE id = 3")
    await _src(f"INSERT INTO {SRC_TABLE} (id, status, total) VALUES (5, 'new', 5.00)")
    real_commit = engine.commit_offsets

    async def crash(*a: Any, **k: Any) -> None:
        raise RuntimeError("simulated crash after MERGE commit")

    monkeypatch.setattr(engine, "commit_offsets", crash)
    deadline = time.monotonic() + 30
    crashed: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        res = await engine.poll_job(ctx, cfg, job["id"])
        if res and res.get("status") == "failed":
            crashed = res
            break
        await asyncio.sleep(1)
    assert crashed is not None and "simulated crash" in crashed["error"]
    assert_run_finished_once(ctx.bus, crashed["run_id"])
    assert await service.get_offsets(ctx, job["id"]) == before  # offsets did not move
    status3 = await _q(trino, f"SELECT status FROM {TARGET} WHERE id = 3")
    assert status3 == [["crash-window"]]  # ... but the MERGE itself was committed
    monkeypatch.setattr(engine, "commit_offsets", real_commit)

    # more changes arrive while "down"; a fresh worker replays the window plus the new events
    await _src(f"DELETE FROM {SRC_TABLE} WHERE id = 5")
    await _src(f"UPDATE {SRC_TABLE} SET paid = true WHERE id = 3")

    async def tick() -> None:
        await engine.poll_job(ctx, cfg, job["id"])

    await _wait_converged(trino, 40, tick)
    dup = await _q(trino, f"SELECT count(*) - count(DISTINCT id) FROM {TARGET}")
    assert dup[0][0] == 0
    after = await service.get_offsets(ctx, job["id"])
    assert all(after[p] >= before.get(p, -1) for p in after) and after != before

    # 4. every batch run published run.finished(target_type='cdc', outputs=[target]) once
    runs_ = ctx.bus.published("run.finished")
    assert runs_ and all(r["target_type"] == "cdc" and r["outputs"] == [TARGET] for r in runs_)
    ids = [r["run_id"] for r in runs_]
    assert len(ids) == len(set(ids))

    lag = await engine.lag(ctx, cfg, await service.get(ctx, job["id"]))
    assert lag["pending_total"] == 0 and lag["error"] is None
