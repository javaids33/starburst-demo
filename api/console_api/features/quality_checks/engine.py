"""Run a check: execute its SQL on Trino, record history, open/resolve incidents, publish run.finished."""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
import uuid
import weakref
from datetime import UTC, datetime
from typing import Any

from ...core import runs, watermark
from ...core.tags import console_tags, source_for
from . import service, templates

log = logging.getLogger("console.quality_checks")

FEATURE_ID = "quality_checks"
SOURCE = source_for(FEATURE_ID)
TIMEOUT_S = 300
CONCURRENCY = 3
CONSUMER = "quality_checks"

_sems: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = weakref.WeakKeyDictionary()
_tasks: set[asyncio.Task[Any]] = set()


def _sem() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _sems.get(loop)
    if sem is None:
        sem = _sems[loop] = asyncio.Semaphore(CONCURRENCY)
    return sem


def utcnow() -> datetime:
    return datetime.now(UTC)


async def _maybe(v: Any) -> Any:
    return await v if inspect.isawaitable(v) else v


async def _incident(ctx: Any, check: dict[str, Any], status: str, run_id: str, observed: Any, message: str) -> None:
    svc = ctx.registry.service("incidents")
    if svc is None:
        return
    key = f"check:{check['id']}"
    if status == "pass":
        await _maybe(svc.resolve(dedup_key=key, resolution="check passed"))
        return
    verb = "failed" if status == "fail" else "errored"
    await _maybe(svc.open(
        kind="quality_fail",
        title=f"Quality check {verb}: {check['name']} on {check['fqn']}",
        severity=check["severity"],
        fqn=check["fqn"],
        detail={"check_id": check["id"], "check_name": check["name"], "kind": check["kind"], "status": status,
                "run_id": run_id, "observed_value": None if observed is None else float(observed),
                "message": message},
        dedup_key=key,
        source_feature=FEATURE_ID,
    ))


async def run_check(
    ctx: Any, check: dict[str, Any], *, trigger: str = "manual", run_id: str | None = None, user: str | None = None,
) -> dict[str, Any]:
    """Execute one check. Always records the run and publishes run.finished exactly once."""
    run_id = run_id or str(uuid.uuid4())
    started = utcnow()
    t0 = time.monotonic()
    status, observed, message, query_id = "error", None, "", None
    cancelled = False
    try:
        async with _sem():
            res = await ctx.trino.execute(
                check["sql"], user=user, source=SOURCE,
                client_tags=console_tags(FEATURE_ID, check=check["id"], run=run_id),
                timeout_s=TIMEOUT_S, max_rows=2,
            )
        query_id = res.query_id
        if res.error:
            message = res.error.message
        else:
            status, observed, message = templates.evaluate(check["kind"], check["params"] or {}, res.rows)
    except asyncio.CancelledError:
        cancelled = True
        message = "cancelled"
    except Exception as e:  # never let a check crash its caller
        log.exception("check %s crashed", check.get("id"))
        message = f"{type(e).__name__}: {e}"
    duration_ms = int((time.monotonic() - t0) * 1000)

    row: dict[str, Any] = {"check_id": check["id"], "run_id": run_id, "trigger": trigger, "started_at": started,
                           "duration_ms": duration_ms, "status": status, "observed_value": observed,
                           "message": message, "query_id": query_id}
    try:
        saved = await ctx.db.fetchrow(
            "INSERT INTO quality_checks_runs (check_id, run_id, trigger, started_at, duration_ms, status, "
            "observed_value, message, query_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            check["id"], run_id, trigger, started, duration_ms, status, observed, message, query_id,
        )
        row = saved or row
    except Exception:
        log.exception("check %s: could not record run %s", check.get("id"), run_id)
    if not cancelled:
        try:
            await _incident(ctx, check, status, run_id, observed, message)
        except Exception:
            log.exception("check %s: incident handling failed", check.get("id"))
    try:
        await runs.finish(
            ctx, target_type="check", target_id=check["id"], target_name=check["name"], run_id=run_id,
            state="cancelled" if cancelled else ("succeeded" if status == "pass" else "failed"),
            trigger=trigger, started_at=started, finished_at=utcnow(),
            error=None if status == "pass" else message, outputs=[],
        )
    finally:
        if cancelled:
            raise asyncio.CancelledError
    return row


def _spawn(coro: Any) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


async def schedule_target(ctx: Any, target_id: Any, params: dict[str, Any] | None, trigger: str) -> str:
    """schedules -> checks: start a run in the background; run.finished follows exactly once."""
    try:
        cid = int(target_id)
    except (TypeError, ValueError) as e:
        raise LookupError(str(target_id)) from e
    check = await service.get(ctx, cid)
    if check is None:
        raise LookupError(str(target_id))
    run_id = str(uuid.uuid4())
    if not check["enabled"]:
        now = utcnow()
        await runs.finish(ctx, target_type="check", target_id=cid, target_name=check["name"], run_id=run_id,
                          state="cancelled", trigger=trigger, started_at=now, finished_at=now,
                          error="check is disabled", outputs=[])
        return run_id
    _spawn(run_check(ctx, check, trigger=trigger if trigger in ("cron", "manual", "api", "write") else "cron",
                     run_id=run_id))
    return run_id


async def process_writes(ctx: Any, limit: int = 500) -> int:
    """Consume completed writes; run trigger_on_write checks for each written table once per batch."""
    async with watermark.batch(ctx, CONSUMER, limit=limit) as rows:
        fqns = {str(r["output_table"]).lower() for r in rows if r.get("output_table") and r.get("state") == "FINISHED"}
        if fqns:
            checks = await ctx.db.fetch(
                "SELECT * FROM quality_checks_checks WHERE enabled AND trigger_on_write AND fqn = ANY(%s) ORDER BY id",
                sorted(fqns),
            )
            if checks:
                await asyncio.gather(*(run_check(ctx, c, trigger="write") for c in checks))
    return len(rows)
