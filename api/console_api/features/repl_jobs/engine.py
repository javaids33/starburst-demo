"""Replication run engine: advisory-locked, watermark-safe full / incremental loads into Iceberg."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from ...core import runs
from ...core.sqlsafe import fqn
from ...core.tags import console_tags, source_for
from . import service, sqlgen

log = logging.getLogger("console.repl_jobs")

FEATURE_ID = "repl_jobs"
SOURCE = source_for(FEATURE_ID)
TIMEOUT_S = 3600
LOCK_POLL_S = 0.5
EVENTS_WAIT_S = 3.0
LOCK_NS = 7_201  # advisory lock namespace (first key)
TRIGGERS = ("manual", "cron", "api", "retry")

_tasks: set[asyncio.Task[Any]] = set()


class RunError(Exception):
    pass


class Stop(Exception):
    """The run ends early without error work (job paused / disabled)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def utcnow() -> datetime:
    return datetime.now(UTC)


async def _maybe(v: Any) -> Any:
    return await v if inspect.isawaitable(v) else v


class _Run:
    def __init__(self, ctx: Any, job: dict[str, Any], run_id: str, run_as: str | None):
        self.ctx = ctx
        self.job = job
        self.run_id = run_id
        self.run_as = run_as
        self.query_ids: list[str] = []
        self.rows_read = 0
        self.rows_written = 0
        self.types: dict[str, str] = {}

    async def sql(self, sql: str, max_rows: int | None = None) -> Any:
        res = await self.ctx.trino.execute(
            sql, user=self.run_as, source=SOURCE, timeout_s=TIMEOUT_S, max_rows=max_rows,
            client_tags=console_tags(FEATURE_ID, job=self.job["id"], run=self.run_id),
        )
        if res.query_id:
            self.query_ids.append(res.query_id)
        if res.error:
            raise RunError(f"{res.error.message}")
        return res

    async def dml_count(self, sql: str, *, prefer_result: bool = False) -> int:
        """Run DML; rows affected from query_events.written_rows when present, else the statement result.

        prefer_result: use the statement's own affected-row count (MERGE reports merged rows; the event's
        written_rows counts Iceberg delete + insert files rows, so an update would count twice).
        """
        res = await self.sql(sql)
        has = bool(res.rows and res.rows[0] and res.rows[0][0] is not None)
        fallback = int(res.rows[0][0]) if has else 0
        if prefer_result and has:
            return fallback
        return await written_rows(self.ctx, res.query_id, fallback)

    async def scalar(self, sql: str) -> Any:
        res = await self.sql(sql, max_rows=1)
        return res.rows[0][0] if res.rows and res.rows[0] else None


async def written_rows(ctx: Any, query_id: str | None, fallback: int) -> int:
    if not query_id:
        return fallback
    waited = 0.0
    while True:
        try:
            v = await ctx.db.fetchval("SELECT written_rows FROM query_events WHERE query_id = %s", query_id)
        except Exception:
            return fallback
        if v is not None:
            return int(v)
        if waited >= EVENTS_WAIT_S:
            return fallback
        await asyncio.sleep(0.25)
        waited += 0.25


# ---------------------------------------------------------------- locking


@contextlib.asynccontextmanager
async def job_lock(ctx: Any, job_id: int) -> Any:
    """Session-level Postgres advisory lock per job; waits (polling) until the previous run finishes."""
    conn_cm = getattr(ctx.db, "connection", None)
    if conn_cm is None:  # FakeDb
        yield
        return
    async with conn_cm() as conn:
        while True:
            cur = await conn.execute("SELECT pg_try_advisory_lock(%s, %s) AS ok", (LOCK_NS, int(job_id)))
            row = await cur.fetchone()
            ok = row["ok"] if isinstance(row, dict) else row[0]
            if ok:
                break
            await asyncio.sleep(LOCK_POLL_S)
        try:
            yield
        finally:
            with contextlib.suppress(Exception):
                await conn.execute("SELECT pg_advisory_unlock(%s, %s)", (LOCK_NS, int(job_id)))


# ---------------------------------------------------------------- run bodies


async def _ensure_target(r: _Run) -> list[str]:
    """Create the target on first run and return the source column names."""
    job = r.job
    cols_res = await r.sql(sqlgen.columns_sql(job["source_catalog"], job["src_schema"], job["src_table"]),
                           max_rows=10000)
    cols = [(str(c[0]), str(c[1])) for c in cols_res.rows]
    if not cols:
        raise RunError(f"source table {job['source_catalog']}.{job['src_schema']}.{job['src_table']} not found")
    r.types = dict(cols)
    exists = await r.sql(sqlgen.table_exists_sql(job["target_catalog"], job["target_schema"], job["target_table"]),
                         max_rows=1)
    if not exists.rows:
        await r.sql(sqlgen.create_schema_sql(job))
        await r.sql(sqlgen.create_target_sql(job))
    return [c[0] for c in cols]


async def _drift_gate(r: _Run) -> None:
    svc = r.ctx.registry.service("repl_schema_drift")
    if svc is None:
        return
    try:
        res = await _maybe(svc.check(r.job["id"]))
    except Exception as e:
        log.warning("repl_schema_drift.check failed for job %s: %s", r.job["id"], e)
        return
    status = (res or {}).get("status") if isinstance(res, dict) else getattr(res, "status", None)
    if status == "paused":
        reason = "schema drift: paused by repl_schema_drift"
        cur = await service.get(r.ctx, r.job["id"])
        if cur is not None and not cur.get("paused_reason"):
            await service.set_paused(r.ctx, r.job["id"], reason)
        raise Stop(reason)


async def _run_incremental(r: _Run, cols: list[str]) -> None:
    job = r.job
    cur_type = r.types.get(job["cursor_column"])
    if cur_type is None:
        raise RunError(f"cursor column {job['cursor_column']!r} not found in source")
    for p in job["pk_columns"]:
        if p not in cols:
            raise RunError(f"pk column {p!r} not found in source")
    state = await r.ctx.db.fetchrow("SELECT watermark FROM repl_jobs_state WHERE job_id = %s", job["id"])
    wm = state["watermark"] if state else None
    new_wm = await r.scalar(sqlgen.max_cursor_sql(job))  # read first: the window is closed at new_wm
    if new_wm is None:
        return  # empty source
    new_wm = str(new_wm)
    where = sqlgen.window_where(job, wm, new_wm, cur_type)
    r.rows_read = int(await r.scalar(sqlgen.count_window_sql(job, where)) or 0)
    if r.rows_read > 0:
        r.rows_written = await r.dml_count(sqlgen.merge_sql(job, cols, where), prefer_result=True)
    # only after the MERGE succeeded
    await _save_state(r.ctx, job["id"], new_wm)


async def _save_state(ctx: Any, job_id: int, watermark: str | None) -> None:
    await ctx.db.execute(
        "INSERT INTO repl_jobs_state (job_id, watermark, last_success_at) VALUES (%s, %s, now()) "
        "ON CONFLICT (job_id) DO UPDATE SET watermark = COALESCE(EXCLUDED.watermark, repl_jobs_state.watermark), "
        "last_success_at = now()", job_id, watermark)


async def _run_full(r: _Run) -> None:
    """Non-atomic: CTAS staging, DELETE target, INSERT from staging, DROP staging."""
    job = r.job
    ctas, delete, insert, drop = sqlgen.full_statements(job)
    await r.sql(sqlgen.drop_staging_sql(job))
    try:
        res = await r.sql(ctas)
        r.rows_read = int(res.rows[0][0]) if res.rows and res.rows[0] else 0
        await r.sql(delete)
        r.rows_written = await r.dml_count(insert)
    finally:
        with contextlib.suppress(Exception):
            await r.sql(drop)
    await _save_state(r.ctx, job["id"], None)


async def _body(r: _Run) -> None:
    job = r.job
    if not job["enabled"]:
        raise Stop("job is disabled")
    if job.get("paused_reason"):
        raise Stop(f"job is paused: {job['paused_reason']}")
    cols = await _ensure_target(r)
    await _drift_gate(r)
    if job["mode"] == "incremental":
        await _run_incremental(r, cols)
    else:
        await _run_full(r)


# ---------------------------------------------------------------- run lifecycle


async def create_run(ctx: Any, job: dict[str, Any], trigger: str, run_as: str | None) -> str:
    run_id = str(uuid.uuid4())
    await ctx.db.execute(
        "INSERT INTO repl_jobs_runs (id, job_id, trigger, run_as, status) VALUES (%s,%s,%s,%s,'queued')",
        run_id, job["id"], trigger if trigger in TRIGGERS else "cron", run_as)
    return run_id


async def execute_run(ctx: Any, job_id: int, run_id: str, trigger: str = "manual",
                      run_as: str | None = None) -> dict[str, Any] | None:
    """Run a queued run to completion. Always records the outcome and publishes run.finished exactly once."""
    job = await service.get(ctx, job_id)
    started = utcnow()
    status, error = "failed", None
    r = _Run(ctx, job or {"id": job_id}, run_id, run_as)
    cancelled = False
    try:
        if job is None:
            error = "job not found"
        else:
            async with job_lock(ctx, job["id"]):
                job = await service.get(ctx, job_id) or job  # re-read: it may have changed while queued
                r.job = job
                await ctx.db.execute("UPDATE repl_jobs_runs SET status = 'running', started_at = now() "
                                     "WHERE id = %s", run_id)
                started = utcnow()
                try:
                    await _body(r)
                    status = "succeeded"
                except Stop as s:
                    status, error = "cancelled", s.reason
    except asyncio.CancelledError:
        cancelled = True
        status, error = "cancelled", "cancelled"
    except Exception as e:
        log.warning("repl job %s run %s failed: %s", job_id, run_id, e)
        status, error = "failed", error or str(e) or type(e).__name__
    outputs = []
    if job is not None:
        outputs = [fqn(job["target_catalog"], job["target_schema"], job["target_table"])]
    try:
        await asyncio.shield(ctx.db.execute(
            "UPDATE repl_jobs_runs SET status = %s, finished_at = now(), rows_read = %s, rows_written = %s, "
            "trino_query_ids = %s, error = %s WHERE id = %s",
            status, r.rows_read, r.rows_written, r.query_ids, error, run_id))
    except Exception:
        log.exception("repl job %s: could not record run %s", job_id, run_id)
    try:
        await runs.finish(
            ctx, target_type="repl", target_id=job_id, target_name=(job or {}).get("name"), run_id=run_id,
            state=status, trigger=trigger, started_at=started, finished_at=utcnow(), error=error, outputs=outputs)
    finally:
        if cancelled:
            raise asyncio.CancelledError
    try:
        return await ctx.db.fetchrow("SELECT * FROM repl_jobs_runs_v WHERE id = %s", run_id)
    except Exception:
        return None


async def run_job(ctx: Any, job_id: int, trigger: str = "manual", run_as: str | None = None) -> dict[str, Any] | None:
    job = await service.get(ctx, job_id)
    if job is None:
        raise service.NotFound(str(job_id))
    run_id = await create_run(ctx, job, trigger, run_as)
    return await execute_run(ctx, job["id"], run_id, trigger, run_as)


def _spawn(coro: Any) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


async def start_run(ctx: Any, job_id: int, trigger: str = "manual", run_as: str | None = None) -> str:
    """Queue a run and execute it in the background; returns run_id."""
    job = await service.get(ctx, job_id)
    if job is None:
        raise service.NotFound(str(job_id))
    run_id = await create_run(ctx, job, trigger, run_as)
    _spawn(execute_run(ctx, job["id"], run_id, trigger, run_as))
    return run_id


async def schedule_target(ctx: Any, target_id: Any, params: dict[str, Any] | None, trigger: str) -> str:
    """schedules -> repl: queue a run; exactly one run.finished follows (also for paused/disabled jobs)."""
    try:
        jid = int(target_id)
    except (TypeError, ValueError) as e:
        raise LookupError(str(target_id)) from e
    try:
        return await start_run(ctx, jid, trigger if trigger in TRIGGERS else "cron", None)
    except service.NotFound as e:
        raise LookupError(str(target_id)) from e
