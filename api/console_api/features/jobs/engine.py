"""Run engine: claim queued runs, execute statements, retry, cancel, heartbeat, stale re-queue."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from ...core import runs as core_runs
from ...core.db import Jsonb
from ...core.tags import console_tags, source_for
from . import params as P
from .outputs import statement_outputs

log = logging.getLogger("console.jobs")

SOURCE = source_for("jobs")
HEARTBEAT_S = 15.0
STALE_S = 120.0
POLL_S = 1.0
STALE_CHECK_S = 30.0
MAX_CONCURRENT = 4
PAGE_WAIT_S = 1.0
EVENTS_WAIT_S = 2.0
PREVIEW_ROWS = 20
MAX_ROWS = 100

# overridable in tests
sleep = asyncio.sleep


def clock() -> datetime:
    return datetime.now(UTC)


@dataclass
class Active:
    run_id: str
    cancelled: bool = False
    query_id: str | None = None
    task: asyncio.Task[Any] | None = None
    extra: dict[str, Any] = field(default_factory=dict)


_ACTIVE: dict[str, Active] = {}


class StatementFailed(Exception):
    pass


# ---------------------------------------------------------------- state transitions


async def terminate(
    ctx: Any, run_id: Any, state: str, error: str | None = None, outputs: list[str] | None = None
) -> bool:
    """queued|running -> terminal exactly once; only the winner publishes run.finished."""
    row = await ctx.db.fetchrow(
        "UPDATE jobs_runs SET state = %s, finished_at = now(), error = %s, "
        "outputs = COALESCE(%s::text[], outputs) "
        "WHERE id = %s AND state IN ('queued', 'running') "
        "RETURNING id, job_id, trigger, started_at, finished_at, error, outputs",
        state, error, outputs, run_id,
    )
    if not row:
        return False
    job = await ctx.db.fetchrow("SELECT name, owner, team FROM jobs_jobs WHERE id = %s", row["job_id"]) or {}
    await core_runs.finish(
        ctx, target_type="job", target_id=str(row["job_id"]), target_name=job.get("name"), run_id=str(row["id"]),
        state=state, trigger=row["trigger"], started_at=row["started_at"], finished_at=row["finished_at"],
        error=row["error"], outputs=row["outputs"] or (), owner=job.get("owner"), team=job.get("team"),
    )
    return True


async def cancel_run(ctx: Any, run_id: Any) -> str | None:
    """Cancel a queued or running run. Returns the resulting state, or None when it is already terminal."""
    ok = await terminate(ctx, run_id, "cancelled", "cancelled by user")
    act = _ACTIVE.get(str(run_id))
    if act is not None:
        act.cancelled = True
        if act.query_id and ctx.trino is not None:
            with contextlib.suppress(Exception):
                await ctx.trino.cancel(act.query_id)
    return "cancelled" if ok else None


async def requeue_stale(ctx: Any, now: datetime | None = None) -> int:
    cutoff = (now or clock()) - timedelta(seconds=STALE_S)
    rows = await ctx.db.fetch(
        "UPDATE jobs_runs SET state = 'queued', heartbeat_at = NULL "
        "WHERE state = 'running' AND (heartbeat_at IS NULL OR heartbeat_at < %s) AND NOT (id::text = ANY(%s)) "
        "RETURNING id",
        cutoff, list(_ACTIVE),
    )
    if rows:
        log.warning("re-queued %d stale job run(s)", len(rows))
    return len(rows)


async def claim(ctx: Any) -> dict[str, Any] | None:
    return await ctx.db.fetchrow(
        "UPDATE jobs_runs SET state = 'running', started_at = COALESCE(started_at, now()), heartbeat_at = now() "
        "WHERE id = (SELECT id FROM jobs_runs WHERE state = 'queued' ORDER BY queued_at "
        "LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *"
    )


# ---------------------------------------------------------------- execution


async def _heartbeat(ctx: Any, run_id: Any) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_S)
        try:
            await ctx.db.execute(
                "UPDATE jobs_runs SET heartbeat_at = now() WHERE id = %s AND state = 'running'", run_id
            )
        except Exception:
            log.warning("heartbeat failed for run %s", run_id, exc_info=True)


def _cell_rows(res: Any) -> int | None:
    if res.update_type and res.rows and res.rows[0] and isinstance(res.rows[0][0], int):
        return int(res.rows[0][0])
    return None


@dataclass
class SqlOutcome:
    query_id: str | None = None
    error: str | None = None
    rows: int | None = None
    result: dict[str, Any] = field(default_factory=dict)
    set_session: dict[str, str] = field(default_factory=dict)
    reset_session: list[str] = field(default_factory=list)


async def _run_sql(ctx: Any, act: Active, sql: str, kw: dict[str, Any], deadline: float | None) -> SqlOutcome:
    """Run one statement with start/fetch_page so the query id is known (and cancellable) early."""
    trino = ctx.trino
    first = await trino.start(sql, max_rows=MAX_ROWS, **kw)
    act.query_id = first.query_id
    out = SqlOutcome(query_id=first.query_id)
    total = len(first.rows)
    last = first
    while last.next_token and last.error is None:
        if act.cancelled:
            await trino.cancel(first.query_id)
            raise asyncio.CancelledError
        if deadline is not None and time.monotonic() > deadline:
            await trino.cancel(first.query_id)
            out.error = "job timeout exceeded"
            return out
        last = await trino.fetch_page(first.query_id, last.next_token, MAX_ROWS, wait_s=PAGE_WAIT_S)
        total += len(last.rows)
    if act.cancelled:
        raise asyncio.CancelledError
    err = first.error or last.error
    if err is not None:
        out.error = err.message
        return out
    out.set_session = dict(last.set_session or first.set_session)
    out.reset_session = list(last.reset_session or first.reset_session)
    out.rows = _cell_rows(first)
    if out.rows is None:
        out.rows = total
    out.result = {
        "columns": [c.name for c in first.columns],
        "rows": first.rows[:PREVIEW_ROWS],
        "update_type": first.update_type,
    }
    return out


async def _run_action(ctx: Any, st: dict[str, Any], run: dict[str, Any]) -> dict[str, Any]:
    fn = ctx.registry.get("job_action", st["action"])
    if fn is None:
        raise StatementFailed(f"unknown job action {st['action']!r}")
    out = fn(ctx, st.get("args") or {}, run)
    if inspect.isawaitable(out):
        out = await out
    return out if isinstance(out, dict) else {"result": out}


async def _attempt(
    ctx: Any, act: Active, run: dict[str, Any], job: dict[str, Any], ver: dict[str, Any], attempt: int
) -> tuple[list[str], str | None]:
    """One pass over all statements. Returns (outputs, error)."""
    statements = ver["statements"]
    rid = run["id"]
    await ctx.db.execute("DELETE FROM jobs_run_statements WHERE run_id = %s", rid)
    await ctx.db.executemany(
        "INSERT INTO jobs_run_statements (run_id, idx, state) VALUES (%s, %s, 'pending')",
        [(rid, i) for i in range(len(statements))],
    )
    session: dict[str, Any] = {k: str(v) for k, v in (ver.get("session") or {}).items()}
    tags = console_tags("jobs", job=job["id"], run=rid) + list(run.get("extra_tags") or [])
    declared = ver.get("params") or {}
    values = run.get("params") or {}
    outputs: list[str] = []
    deadline = time.monotonic() + (job["timeout_s"] or 3600)
    run_ctx = {
        "id": str(rid), "job_id": str(job["id"]), "job_name": job["name"], "version": run["version"],
        "trigger": run["trigger"], "params": values, "run_as": run["run_as"], "attempt": attempt,
        "catalog": job.get("catalog"), "schema": job.get("schema_name"),
    }
    for idx, st in enumerate(statements):
        await ctx.db.execute(
            "UPDATE jobs_run_statements SET state = 'running', started_at = now() WHERE run_id = %s AND idx = %s",
            rid, idx,
        )
        if act.cancelled:
            raise asyncio.CancelledError
        qid: str | None = None
        rows: int | None = None
        result: dict[str, Any] = {}
        err: str | None = None
        written: list[str] = []
        try:
            if st["kind"] == "action":
                result = await _run_action(ctx, st, run_ctx)
                written = [str(o) for o in (result.get("outputs") or [])]
                if isinstance(result.get("set_session"), dict):
                    session.update({k: str(v) for k, v in result["set_session"].items()})
                if isinstance(result.get("rows"), int):
                    rows = result["rows"]
            else:
                sql = P.substitute(st["sql"], declared, values)
                kw = {
                    "user": run["run_as"], "source": SOURCE, "catalog": job.get("catalog"),
                    "schema": job.get("schema_name"), "client_tags": tags, "session": dict(session) or None,
                }
                o = await _run_sql(ctx, act, sql, kw, deadline)
                qid = o.query_id
                if o.error is not None:
                    err = o.error
                else:
                    session.update(o.set_session)
                    for k in o.reset_session:
                        session.pop(k, None)
                    rows, result = o.rows, o.result
                    written = await statement_outputs(
                        ctx, sql, qid, job.get("catalog"), job.get("schema_name"), wait_s=EVENTS_WAIT_S
                    )
        except asyncio.CancelledError:
            raise
        except P.ParamError as e:
            err = str(e)
        except Exception as e:
            log.warning("job %s run %s statement %d failed: %s", job["name"], rid, idx, e)
            err = f"{type(e).__name__}: {e}"
        for w in written:
            if w not in outputs:
                outputs.append(w)
        await ctx.db.execute(
            "UPDATE jobs_run_statements SET state = %s, finished_at = now(), trino_query_id = %s, rows = %s, "
            "result = %s, error = %s WHERE run_id = %s AND idx = %s",
            "failed" if err else "succeeded", qid, rows, Jsonb(result), err, rid, idx,
        )
        await ctx.db.execute("UPDATE jobs_runs SET outputs = %s::text[] WHERE id = %s", outputs, rid)
        if err:
            await ctx.db.execute(
                "UPDATE jobs_run_statements SET state = 'skipped' WHERE run_id = %s AND idx > %s", rid, idx
            )
            return outputs, f"statement {idx + 1} failed: {err}"
    return outputs, None


async def execute_run(ctx: Any, run: dict[str, Any]) -> None:
    rid = str(run["id"])
    act = _ACTIVE.setdefault(rid, Active(rid))
    hb = asyncio.create_task(_heartbeat(ctx, run["id"]))
    try:
        job = await ctx.db.fetchrow("SELECT * FROM jobs_jobs WHERE id = %s", run["job_id"])
        ver = job and await ctx.db.fetchrow(
            "SELECT * FROM jobs_versions WHERE job_id = %s AND version = %s", run["job_id"], run["version"]
        )
        if not job or not ver:
            await terminate(ctx, run["id"], "failed", "job or version no longer exists")
            return
        max_attempts = 1 + max(0, int(job["retries"] or 0))
        attempt = 1
        outputs: list[str] = []
        while True:
            await ctx.db.execute("UPDATE jobs_runs SET attempt = %s WHERE id = %s", attempt, run["id"])
            try:
                outputs, error = await _attempt(ctx, act, run, job, ver, attempt)
            except asyncio.CancelledError:
                if act.cancelled:
                    return  # cancel_run already moved the run to cancelled
                raise
            if act.cancelled:
                return
            if error is None:
                await terminate(ctx, run["id"], "succeeded", None, outputs)
                return
            if attempt >= max_attempts:
                await terminate(ctx, run["id"], "failed", error, outputs)
                return
            await ctx.db.execute("UPDATE jobs_runs SET error = %s WHERE id = %s", error, run["id"])
            wait = float(job["retry_backoff_s"] or 0) * attempt
            if wait:
                await _cancellable_sleep(act, wait)
            if act.cancelled:
                return
            attempt += 1
    except asyncio.CancelledError:
        raise  # shutdown: heartbeat stops, stale re-queue picks the run up later
    except Exception as e:
        log.exception("job run %s crashed", rid)
        await terminate(ctx, run["id"], "failed", f"engine error: {type(e).__name__}: {e}")
    finally:
        hb.cancel()
        _ACTIVE.pop(rid, None)


async def _cancellable_sleep(act: Active, seconds: float) -> None:
    end = time.monotonic() + seconds
    while not act.cancelled and time.monotonic() < end:
        await sleep(min(1.0, max(0.0, end - time.monotonic())))


# ---------------------------------------------------------------- worker loop


async def tick(ctx: Any, tasks: set[asyncio.Task[Any]]) -> int:
    """Claim up to the free slots; returns how many runs were started."""
    started = 0
    while len(tasks) < MAX_CONCURRENT:
        run = await claim(ctx)
        if not run:
            break
        act = Active(str(run["id"]))
        _ACTIVE[act.run_id] = act
        t = asyncio.create_task(execute_run(ctx, run), name=f"job-run-{run['id']}")
        act.task = t
        tasks.add(t)
        t.add_done_callback(tasks.discard)
        started += 1
    return started


async def run_worker(ctx: Any) -> None:
    tasks: set[asyncio.Task[Any]] = set()
    await requeue_stale(ctx)
    last_stale = time.monotonic()
    try:
        while True:
            try:
                await tick(ctx, tasks)
                if time.monotonic() - last_stale > STALE_CHECK_S:
                    await requeue_stale(ctx)
                    last_stale = time.monotonic()
            except Exception:
                log.exception("jobs worker tick failed")
            await asyncio.sleep(POLL_S)
    finally:
        for t in list(tasks):
            t.cancel()
