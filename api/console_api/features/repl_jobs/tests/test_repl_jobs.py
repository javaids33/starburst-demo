from __future__ import annotations

import asyncio
from typing import Any

import pytest

from console_api.features.repl_jobs import ReplJobsService, engine, service, sqlgen
from console_api.testing.db import app_client, assert_run_finished_once

from .conftest import JOB, FakeDrift, script_source

pytestmark = pytest.mark.pg_features("repl_jobs")

WM = "2026-01-02 00:00:00.000000 UTC"
EXPECTED_MERGE = (
    'MERGE INTO "iceberg"."scratch_repl_jobs"."orders" t USING (SELECT "order_id", "status", "updated_at" '
    'FROM "src_pg"."public"."orders" WHERE "updated_at" > TIMESTAMP \'2026-01-01 00:00:00.000000 UTC\' '
    'AND "updated_at" <= TIMESTAMP \'2026-01-02 00:00:00.000000 UTC\') s ON t."order_id" = s."order_id" '
    'WHEN MATCHED THEN UPDATE SET "status" = s."status", "updated_at" = s."updated_at" '
    'WHEN NOT MATCHED THEN INSERT ("order_id", "status", "updated_at") '
    'VALUES (s."order_id", s."status", s."updated_at")'
)


def _job(**kw: Any) -> dict[str, Any]:
    return {**JOB, "target_catalog": "iceberg", "lookback_seconds": 0, **kw}


def test_merge_sql_exact() -> None:
    where = sqlgen.window_where(_job(), "2026-01-01 00:00:00.000000 UTC", WM, "timestamp(6) with time zone")
    sql = sqlgen.merge_sql(_job(), ["order_id", "status", "updated_at"], where)
    assert sql == EXPECTED_MERGE


def test_lookback_and_types() -> None:
    j = _job(lookback_seconds=300)
    w = sqlgen.window_where(j, "2026-01-01 00:00:00", "2026-01-02 00:00:00", "timestamp(6)")
    assert "> TIMESTAMP '2026-01-01 00:00:00' - INTERVAL '300' SECOND" in w
    assert sqlgen.window_where(_job(), None, "5", "bigint") == '"updated_at" <= 5'
    assert sqlgen.window_where(j, "10", "20", "integer") == '"updated_at" > 10 - 300 AND "updated_at" <= 20'
    with pytest.raises(ValueError):
        sqlgen.cursor_literal("1; DROP", "bigint")


def test_full_statements_and_create() -> None:
    ctas, delete, insert, drop = sqlgen.full_statements(_job(mode="full"))
    assert ctas == ('CREATE TABLE "iceberg"."scratch_repl_jobs"."orders__staging" WITH (format_version = 2) '
                    'AS SELECT * FROM "src_pg"."public"."orders"')
    assert delete == 'DELETE FROM "iceberg"."scratch_repl_jobs"."orders"'
    assert insert == ('INSERT INTO "iceberg"."scratch_repl_jobs"."orders" SELECT * FROM '
                      '"iceberg"."scratch_repl_jobs"."orders__staging"')
    assert drop.startswith("DROP TABLE IF EXISTS")
    assert sqlgen.create_target_sql(_job()) == (
        'CREATE TABLE "iceberg"."scratch_repl_jobs"."orders" WITH (format_version = 2) AS SELECT * FROM '
        '"src_pg"."public"."orders" WITH NO DATA')


def test_normalize_validation() -> None:
    with pytest.raises(service.SpecError):
        service.normalize({**JOB, "cursor_column": None})
    with pytest.raises(service.SpecError):
        service.normalize({**JOB, "src_table": "x; drop"})
    with pytest.raises(service.SpecError):
        service.normalize({**JOB, "mode": "bogus"})
    assert service.normalize({**JOB, "mode": "full", "pk_columns": [], "cursor_column": None})["mode"] == "full"


async def test_incremental_run_saves_watermark(ctx: Any, trino: Any) -> None:
    script_source(trino)
    job = await service.create(ctx, JOB)
    await service.reset_watermark(ctx, job["id"], "2026-01-01 00:00:00.000000 UTC")
    row = await engine.run_job(ctx, job["id"], "manual", "bob")
    assert row["status"] == "succeeded" and row["rows_read"] == 3 and row["rows_written"] == 3
    assert [c["sql"] for c in trino.calls if c["sql"].startswith("MERGE")] == [EXPECTED_MERGE]
    assert all(c["source"] == "console-repl_jobs" for c in trino.calls)
    assert any(t == f"job:{job['id']}" for t in trino.calls[0]["tags"])
    assert any(c["sql"].startswith("CREATE TABLE") for c in trino.calls) is False  # target already existed
    after = await service.get(ctx, job["id"])
    assert after["watermark"] == WM and after["last_success_at"] is not None
    fin = assert_run_finished_once(ctx.bus, str(row["id"]))
    assert fin["state"] == "succeeded" and fin["target_type"] == "repl"
    assert fin["outputs"] == ["iceberg.scratch_repl_jobs.orders"]


async def test_first_run_creates_target(ctx: Any, trino: Any) -> None:
    script_source(trino)
    trino.when(r"information_schema\.tables", ["x"], [])
    job = await service.create(ctx, JOB)
    row = await engine.run_job(ctx, job["id"])
    assert row["status"] == "succeeded"
    sqls = [c["sql"] for c in trino.calls]
    assert any(s.startswith("CREATE SCHEMA IF NOT EXISTS") for s in sqls)
    assert any("WITH NO DATA" in s for s in sqls)
    # no previous watermark -> no lower bound
    merge = next(s for s in sqls if s.startswith("MERGE"))
    assert 'WHERE "updated_at" <= TIMESTAMP' in merge


async def test_no_changes_writes_zero_and_keeps_watermark(ctx: Any, trino: Any) -> None:
    script_source(trino, count=0)
    job = await service.create(ctx, JOB)
    await service.reset_watermark(ctx, job["id"], WM)
    row = await engine.run_job(ctx, job["id"])
    assert row["status"] == "succeeded" and row["rows_written"] == 0 and row["rows_read"] == 0
    assert not any(c["sql"].startswith("MERGE") for c in trino.calls)
    assert (await service.get(ctx, job["id"]))["watermark"] == WM


async def test_failure_keeps_watermark(ctx: Any, trino: Any) -> None:
    script_source(trino)
    trino.when(r"^MERGE", error="boom: merge failed")
    job = await service.create(ctx, JOB)
    old = "2026-01-01 00:00:00.000000 UTC"
    await service.reset_watermark(ctx, job["id"], old)
    row = await engine.run_job(ctx, job["id"])
    assert row["status"] == "failed" and "boom" in row["error"]
    assert (await service.get(ctx, job["id"]))["watermark"] == old
    fin = assert_run_finished_once(ctx.bus, str(row["id"]))
    assert fin["state"] == "failed" and fin["error"]


async def test_overlapping_triggers_serialized(ctx: Any, trino: Any) -> None:
    script_source(trino)
    job = await service.create(ctx, JOB)
    ids = [await engine.create_run(ctx, job, "manual", None) for _ in range(3)]
    await asyncio.gather(*(engine.execute_run(ctx, job["id"], i) for i in ids))
    assert trino.peak == 1
    for i in ids:
        assert_run_finished_once(ctx.bus, i)
    done = await ctx.db.fetchval("SELECT count(*) FROM repl_jobs_runs WHERE status = 'succeeded'")
    assert done == 3


async def test_drift_pause_stops_run(ctx: Any, trino: Any) -> None:
    script_source(trino)
    drift = FakeDrift("paused")
    ctx.registry.register("service", "repl_schema_drift", drift)
    job = await service.create(ctx, JOB)
    row = await engine.run_job(ctx, job["id"])
    assert row["status"] == "cancelled" and "drift" in row["error"]
    assert drift.calls == [job["id"]]
    assert not any(c["sql"].startswith("MERGE") for c in trino.calls)
    assert (await service.get(ctx, job["id"]))["paused_reason"]
    assert_run_finished_once(ctx.bus, str(row["id"]))


async def test_full_mode(ctx: Any, trino: Any) -> None:
    script_source(trino)
    trino.when(r"^CREATE TABLE .*__staging", ["rows"], [[7]])
    trino.when(r"^INSERT INTO", ["rows"], [[7]])
    job = await service.create(ctx, {**JOB, "mode": "full", "pk_columns": [], "cursor_column": None})
    row = await engine.run_job(ctx, job["id"])
    assert row["status"] == "succeeded" and row["rows_read"] == 7 and row["rows_written"] == 7
    order = [c["sql"].split(" ")[0] for c in trino.calls if "__staging" in c["sql"] or c["sql"].startswith("DELETE")]
    assert order == ["DROP", "CREATE", "DELETE", "INSERT", "DROP"]


async def test_full_failure_drops_staging(ctx: Any, trino: Any) -> None:
    script_source(trino)
    trino.when(r"^INSERT INTO", error="insert failed")
    job = await service.create(ctx, {**JOB, "mode": "full", "pk_columns": [], "cursor_column": None})
    row = await engine.run_job(ctx, job["id"])
    assert row["status"] == "failed"
    assert trino.calls[-1]["sql"].startswith("DROP TABLE IF EXISTS") and "__staging" in trino.calls[-1]["sql"]


async def test_schedule_target_disabled_and_missing(ctx: Any, trino: Any) -> None:
    script_source(trino)
    job = await service.create(ctx, {**JOB, "enabled": False})
    run_id = await engine.schedule_target(ctx, job["id"], {}, "cron")
    await asyncio.gather(*list(engine._tasks))
    assert assert_run_finished_once(ctx.bus, run_id)["state"] == "cancelled"
    with pytest.raises(LookupError):
        await engine.schedule_target(ctx, 99999, {}, "cron")


async def test_service_resolve_target(ctx: Any) -> None:
    job = await service.create(ctx, JOB)
    svc = ReplJobsService(ctx)
    assert await svc.resolve_target("repl", "orders_repl") == str(job["id"])
    assert await svc.resolve_target("repl", "nope") is None


async def test_api(ctx: Any, trino: Any) -> None:
    script_source(trino)
    async with app_client(["repl_jobs"], ctx=ctx, user="alice", run_migrations=False) as c:
        r = await c.post("/api/v1/repl_jobs/jobs", json=JOB)
        assert r.status_code == 201, r.text
        jid = r.json()["id"]
        assert (await c.post("/api/v1/repl_jobs/jobs", json=JOB)).status_code == 409
        assert (await c.post("/api/v1/repl_jobs/jobs", json={**JOB, "name": "x", "cursor_column": None})
                ).status_code == 422
        lst = (await c.get("/api/v1/repl_jobs/jobs")).json()
        assert lst["total"] == 1 and lst["items"][0]["name"] == "orders_repl"
        assert (await c.get("/api/v1/repl_jobs/jobs/")).status_code == 200
        r = await c.post(f"/api/v1/repl_jobs/jobs/{jid}/run?wait=true")
        assert r.status_code == 202 and r.json()["run"]["status"] == "succeeded"
        runs = (await c.get(f"/api/v1/repl_jobs/jobs/{jid}/runs")).json()
        assert runs["total"] == 1 and runs["items"][0]["job_name"] == "orders_repl"
        # reset-watermark is admin only
        assert (await c.post(f"/api/v1/repl_jobs/jobs/{jid}/reset-watermark")).status_code == 403
        p = await c.post(f"/api/v1/repl_jobs/jobs/{jid}/pause", json={"reason": "maint"})
        assert p.json()["paused_reason"] == "maint"
        assert (await c.post(f"/api/v1/repl_jobs/jobs/{jid}/run")).status_code == 409
        assert (await c.post(f"/api/v1/repl_jobs/jobs/{jid}/resume")).json()["paused_reason"] is None
        assert (await c.get("/api/v1/repl_jobs/jobs/999")).status_code == 404
        assert (await c.delete(f"/api/v1/repl_jobs/jobs/{jid}")).status_code == 204
    async with app_client(["repl_jobs"], ctx=ctx, user="admin", run_migrations=False) as c:
        j = (await c.post("/api/v1/repl_jobs/jobs", json=JOB)).json()
        r = await c.post(f"/api/v1/repl_jobs/jobs/{j['id']}/reset-watermark")
        assert r.status_code == 200 and r.json()["watermark"] is None


async def test_merge_rows_written_uses_statement_count_not_event_rows(ctx: Any, trino: Any, monkeypatch: Any) -> None:
    async def fake_written(_ctx: Any, _qid: Any, _fb: int) -> int:
        return 2  # Iceberg delete + insert rows for one updated row

    monkeypatch.setattr(engine, "written_rows", fake_written)
    script_source(trino, count=1, merged=1)
    job = await service.create(ctx, JOB)
    await service.reset_watermark(ctx, job["id"], "2026-01-01 00:00:00.000000 UTC")
    row = await engine.run_job(ctx, job["id"], "manual", "bob")
    assert row["rows_read"] == 1 and row["rows_written"] == 1
