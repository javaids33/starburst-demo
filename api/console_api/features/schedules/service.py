"""Scheduler core: tick, fire, run.finished reconciliation, CRUD helpers."""

from __future__ import annotations

import inspect
import statistics
from datetime import UTC, datetime, timedelta
from typing import Any

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from . import cronutil
from .planner import plan_due

STALE_AFTER = timedelta(hours=24)
FINISHED_STATES = {"succeeded", "failed", "cancelled"}
TARGET_TYPES = ("job", "dag", "mv", "check", "repl")


def utcnow() -> datetime:
    return datetime.now(UTC)


class ScheduleError(ValueError):
    """Invalid schedule input (maps to HTTP 422)."""


class DuplicateName(ScheduleError):
    """Schedule name already exists (maps to HTTP 409)."""


def _dt(v: Any) -> datetime | None:
    if v is None or isinstance(v, datetime):
        return v
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


# ------------------------------------------------------------------ CRUD


def _validate(cron: str, tz: str) -> None:
    try:
        cronutil.validate(cron, tz)
    except cronutil.CronError as e:
        raise ScheduleError(str(e)) from e


async def create_schedule(ctx: Any, data: dict[str, Any], owner: str | None = None) -> dict[str, Any]:
    _validate(data["cron"], data.get("timezone", "UTC"))
    tz = data.get("timezone", "UTC")
    nxt = cronutil.next_after(data["cron"], tz, utcnow())
    tid = str(data["target_id"])
    name = data.get("name") or f"{data['target_type']}:{data.get('target_name') or tid}"
    try:
        return await ctx.db.fetchrow(
            "INSERT INTO schedules_schedules (name, target_type, target_id, target_name, params, cron, timezone, "
            "enabled, misfire_policy, max_concurrent, failure_limit, owner, next_run_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            name,
            data["target_type"],
            tid,
            data.get("target_name") or tid,
            Jsonb(data.get("params") or {}),
            data["cron"],
            tz,
            data.get("enabled", True),
            data.get("misfire_policy", "skip"),
            data.get("max_concurrent", 1),
            data.get("failure_limit", 5),
            data.get("owner") or owner,
            nxt,
        )
    except UniqueViolation as e:
        raise DuplicateName(f"schedule named {name!r} already exists") from e


UPDATABLE = (
    "name",
    "target_type",
    "target_id",
    "target_name",
    "params",
    "cron",
    "timezone",
    "enabled",
    "misfire_policy",
    "max_concurrent",
    "failure_limit",
    "owner",
)


async def update_schedule(ctx: Any, sid: Any, patch: dict[str, Any]) -> dict[str, Any] | None:
    cur = await ctx.db.fetchrow("SELECT * FROM schedules_schedules WHERE id = %s", sid)
    if cur is None:
        return None
    merged = {**cur, **{k: v for k, v in patch.items() if k in UPDATABLE and v is not None}}
    _validate(merged["cron"], merged["timezone"])
    sets, args = [], []
    for k in UPDATABLE:
        if k in patch and patch[k] is not None:
            sets.append(f"{k} = %s")
            args.append(Jsonb(patch[k]) if k == "params" else (str(patch[k]) if k == "target_id" else patch[k]))
    recompute = any(k in patch for k in ("cron", "timezone")) or (patch.get("enabled") is True and not cur["enabled"])
    if recompute:
        sets.append("next_run_at = %s")
        args.append(cronutil.next_after(merged["cron"], merged["timezone"], utcnow()))
    if patch.get("enabled") is True and not cur["enabled"]:
        sets.append("consecutive_failures = 0")
    if not sets:
        return cur
    try:
        return await ctx.db.fetchrow(
            f"UPDATE schedules_schedules SET {', '.join(sets)} WHERE id = %s RETURNING *", *args, sid
        )
    except UniqueViolation as e:
        raise DuplicateName(f"schedule named {patch.get('name')!r} already exists") from e


async def upsert_for_target(
    ctx: Any, target_type: str, target_id: Any, cron: str, **opts: Any
) -> dict[str, Any]:
    """Create or update the schedule of a target (identity: target_type + target_id + name)."""
    tid = str(target_id)
    tname = opts.get("target_name") or tid
    name = opts.get("name") or f"{target_type}:{tname}"
    data = {"target_type": target_type, "target_id": tid, "cron": cron, "name": name, "target_name": tname}
    for k in ("params", "timezone", "enabled", "misfire_policy", "max_concurrent", "failure_limit", "owner"):
        if opts.get(k) is not None:
            data[k] = opts[k]
    row = await ctx.db.fetchrow(
        "SELECT id FROM schedules_schedules WHERE target_type = %s AND target_id = %s AND name = %s",
        target_type,
        tid,
        name,
    )
    if row is None:
        return await create_schedule(ctx, data)
    patch = {k: v for k, v in data.items() if k not in ("name", "target_type", "target_id")}
    return await update_schedule(ctx, row["id"], patch) or row


async def list_for_target(ctx: Any, target_type: str, target_id: Any) -> list[dict[str, Any]]:
    return await ctx.db.fetch(
        "SELECT * FROM schedules_schedules WHERE target_type = %s AND target_id = %s ORDER BY name",
        target_type,
        str(target_id),
    )


async def pause_for_target(ctx: Any, target_type: str, target_id: Any, name: str | None = None) -> int:
    if name:
        return await ctx.db.execute(
            "UPDATE schedules_schedules SET enabled = false WHERE target_type = %s AND target_id = %s AND name = %s",
            target_type,
            str(target_id),
            name,
        )
    return await ctx.db.execute(
        "UPDATE schedules_schedules SET enabled = false WHERE target_type = %s AND target_id = %s",
        target_type,
        str(target_id),
    )


async def delete_for_target(ctx: Any, target_type: str, target_id: Any) -> int:
    """Remove every schedule of a target (used when the target itself is deleted)."""
    return await ctx.db.execute(
        "DELETE FROM schedules_schedules WHERE target_type = %s AND target_id = %s", target_type, str(target_id)
    )


async def resume(ctx: Any, sid: Any) -> dict[str, Any] | None:
    row = await update_schedule(ctx, sid, {"enabled": True})
    if row is not None:
        await _incident_resolve(ctx, row["id"])
    return row


# ------------------------------------------------------------------ incidents


async def _maybe_await(v: Any) -> Any:
    return await v if inspect.isawaitable(v) else v


async def _incident_open(ctx: Any, s: dict[str, Any], failures: int) -> None:
    svc = ctx.registry.get("service", "incidents")
    if svc is None:
        return
    try:
        await _maybe_await(
            svc.open(
                "schedule_paused",
                f"Schedule {s['name']} paused after {failures} consecutive failures",
                "warning",
                None,
                {"schedule_id": str(s["id"]), "name": s["name"], "target_type": s["target_type"],
                 "target_id": s["target_id"], "consecutive_failures": failures},
                f"schedule_paused:{s['id']}",
                "schedules",
            )
        )
    except Exception:
        ctx.log.exception("incidents.open failed for schedule %s", s["id"])


async def _incident_resolve(ctx: Any, sid: Any) -> None:
    svc = ctx.registry.get("service", "incidents")
    if svc is None:
        return
    try:
        await _maybe_await(svc.resolve(dedup_key=f"schedule_paused:{sid}", resolution="schedule resumed"))
    except Exception:
        ctx.log.exception("incidents.resolve failed for schedule %s", sid)


# ------------------------------------------------------------------ firing


async def _outcome(tx: Any, sid: Any, state: str) -> dict[str, Any] | None:
    """Update consecutive_failures; returns the schedule row when it was just auto-paused."""
    if state == "succeeded":
        await tx.execute("UPDATE schedules_schedules SET consecutive_failures = 0 WHERE id = %s", sid)
        return None
    if state != "failed":
        return None
    row = await tx.fetchrow(
        "UPDATE schedules_schedules SET consecutive_failures = consecutive_failures + 1 WHERE id = %s RETURNING *", sid
    )
    if row and row["failure_limit"] > 0 and row["consecutive_failures"] >= row["failure_limit"] and row["enabled"]:
        return await tx.fetchrow("UPDATE schedules_schedules SET enabled = false WHERE id = %s RETURNING *", sid)
    return None


async def _insert_fire(tx: Any, sid: Any, scheduled_for: datetime, now: datetime, state: str, reason: str | None,
                       run_id: str | None = None) -> dict[str, Any]:
    finished = now if state in ("skipped", "failed") else None
    return await tx.fetchrow(
        "INSERT INTO schedules_fires (schedule_id, scheduled_for, fired_at, target_run_id, state, reason, "
        "finished_at, duration_s) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (schedule_id, scheduled_for) DO NOTHING RETURNING *",
        sid, scheduled_for, now, run_id, state, reason, finished, 0.0 if finished else None,
    )


async def _launch(
    ctx: Any, tx: Any, s: dict[str, Any], scheduled_for: datetime, now: datetime, trigger: str,
    reason: str | None, out: dict[str, Any],
) -> dict[str, Any] | None:
    """Fire one occurrence inside `tx`. Returns the fire row (None when the unique key already existed)."""
    open_n = await tx.fetchval(
        "SELECT count(*) FROM schedules_fires WHERE schedule_id = %s AND state = 'fired' AND fired_at > %s",
        s["id"], now - STALE_AFTER,
    )
    if int(open_n or 0) >= s["max_concurrent"]:
        return await _insert_fire(tx, s["id"], scheduled_for, now, "skipped",
                                  f"max_concurrent={s['max_concurrent']} reached ({open_n} open)")
    fn = ctx.registry.get("schedule_target", s["target_type"])
    if fn is None:
        return await _insert_fire(tx, s["id"], scheduled_for, now, "skipped",
                                  f"target type {s['target_type']!r} is not installed")
    try:
        run_id = await fn(ctx, s["target_id"], s["params"] or {}, trigger)
    except LookupError as e:
        return await _insert_fire(tx, s["id"], scheduled_for, now, "skipped", f"target not found: {e}")
    except Exception as e:
        ctx.log.exception("schedule %s: target %s/%s failed to start", s["name"], s["target_type"], s["target_id"])
        fire = await _insert_fire(tx, s["id"], scheduled_for, now, "failed", f"launch error: {e}"[:500])
        paused = await _outcome(tx, s["id"], "failed")
        if paused:
            out["paused"].append((paused, paused["consecutive_failures"]))
        return fire
    fire = await _insert_fire(tx, s["id"], scheduled_for, now, "fired", reason, str(run_id))
    if fire is not None:
        out["events"].append(
            {"schedule_id": str(s["id"]), "fire_id": str(fire["id"]), "target_type": s["target_type"],
             "target_id": s["target_id"], "run_id": run_id}
        )
    await tx.execute("UPDATE schedules_schedules SET last_run_at = %s WHERE id = %s", now, s["id"])
    return fire


async def _publish(ctx: Any, out: dict[str, Any]) -> None:
    for ev in out["events"]:
        ctx.bus.publish("schedule.fired", ev)
    for row, n in out["paused"]:
        await _incident_open(ctx, row, n)


async def tick(ctx: Any, now: datetime | None = None, limit: int = 50) -> int:
    """Claim and fire due schedules. Returns the number of fires (all states) written."""
    now = now or utcnow()
    out: dict[str, Any] = {"events": [], "paused": []}
    written = 0
    async with ctx.db.transaction() as tx:
        due = await tx.fetch(
            "SELECT * FROM schedules_schedules WHERE enabled AND next_run_at <= %s "
            "ORDER BY next_run_at LIMIT %s FOR UPDATE SKIP LOCKED",
            now, limit,
        )
        for s in due:
            try:
                plan = plan_due(s["cron"], s["timezone"], s["next_run_at"], now, s["misfire_policy"])
            except Exception as e:  # unparsable cron: park the schedule
                ctx.log.error("schedule %s has an invalid cron: %s", s["name"], e)
                await tx.execute("UPDATE schedules_schedules SET enabled = false WHERE id = %s", s["id"])
                continue
            if plan.skipped_for is not None:
                if await _insert_fire(tx, s["id"], plan.skipped_for, now, "skipped", plan.skipped_reason):
                    written += 1
            if plan.fire_for is not None:
                if await _launch(ctx, tx, s, plan.fire_for, now, "cron", plan.fire_reason, out):
                    written += 1
            await tx.execute("UPDATE schedules_schedules SET next_run_at = %s WHERE id = %s", plan.next_run_at, s["id"])
    await _publish(ctx, out)
    return written


async def run_now(ctx: Any, sid: Any) -> dict[str, Any] | None:
    """Fire immediately without touching next_run_at. Returns the fire row (None when schedule missing)."""
    now = utcnow()
    out: dict[str, Any] = {"events": [], "paused": []}
    async with ctx.db.transaction() as tx:
        s = await tx.fetchrow("SELECT * FROM schedules_schedules WHERE id = %s FOR UPDATE", sid)
        if s is None:
            return None
        fire = await _launch(ctx, tx, s, now, now, "manual", "run-now", out)
    await _publish(ctx, out)
    return fire


# ------------------------------------------------------------------ run.finished


# Targets that run as another feature's run: run.finished is published by the underlying engine.
RUN_EVENT_TYPE_ALIASES: dict[str, tuple[str, ...]] = {"job": ("mv",)}


def _schedule_types_for(event_type: Any) -> list[str]:
    t = str(event_type)
    return [t, *RUN_EVENT_TYPE_ALIASES.get(t, ())]


async def handle_finished(ctx: Any, evt: dict[str, Any]) -> bool:
    """Apply one run.finished event to its open fire. False when no matching fire exists (yet)."""
    state = evt.get("state")
    run_id = evt.get("run_id")
    if state not in FINISHED_STATES or run_id is None:
        return False
    out: dict[str, Any] = {"events": [], "paused": []}
    async with ctx.db.transaction() as tx:
        f = await tx.fetchrow(
            "SELECT f.id, f.schedule_id, f.fired_at FROM schedules_fires f "
            "JOIN schedules_schedules s ON s.id = f.schedule_id "
            "WHERE f.target_run_id = %s AND f.state = 'fired' AND s.target_type = ANY(%s) FOR UPDATE OF f",
            str(run_id), _schedule_types_for(evt.get("target_type")),
        )
        if f is None:
            return False
        fin = _dt(evt.get("finished_at")) or utcnow()
        start = _dt(evt.get("started_at")) or f["fired_at"]
        duration = max(0.0, (fin - start).total_seconds())
        await tx.execute(
            "UPDATE schedules_fires SET state = %s, finished_at = %s, duration_s = %s, reason = COALESCE(%s, reason) "
            "WHERE id = %s",
            state, fin, duration, (evt.get("error") or None) if state == "failed" else None, f["id"],
        )
        paused = await _outcome(tx, f["schedule_id"], state)
        if paused:
            out["paused"].append((paused, paused["consecutive_failures"]))
        if state == "succeeded":
            ds = await tx.fetch(
                "SELECT duration_s FROM schedules_fires WHERE schedule_id = %s AND state = 'succeeded' "
                "AND duration_s IS NOT NULL ORDER BY fired_at DESC LIMIT 10",
                f["schedule_id"],
            )
            if ds:
                med = statistics.median(float(r["duration_s"]) for r in ds)
                await tx.execute(
                    "UPDATE schedules_schedules SET est_duration_s = %s WHERE id = %s",
                    int(round(med)), f["schedule_id"],
                )
    await _publish(ctx, out)
    return True


async def expire_stale(ctx: Any, now: datetime | None = None) -> int:
    now = now or utcnow()
    return await ctx.db.execute(
        "UPDATE schedules_fires SET state = 'failed', reason = 'no run.finished received', finished_at = %s, "
        "duration_s = EXTRACT(EPOCH FROM (%s - fired_at)) WHERE state = 'fired' AND fired_at < %s",
        now, now, now - STALE_AFTER,
    )


ORPHAN_AFTER = timedelta(seconds=30)


async def reconcile_orphans(ctx: Any, now: datetime | None = None) -> int:
    """Close open fires of job/mv schedules whose job run already finished.

    run.finished is an in-memory event: when it is lost (API restart, worker lag) the fire would stay 'fired' for
    STALE_AFTER and `max_concurrent=1` would then skip every later cron occurrence ("max_concurrent=1 reached").
    The jobs run row is the durable truth, so replay its terminal state through handle_finished.
    """
    now = now or utcnow()
    try:
        rows = await ctx.db.fetch(
            "SELECT f.target_run_id, r.state, r.started_at, r.finished_at, r.error FROM schedules_fires f "
            "JOIN schedules_schedules s ON s.id = f.schedule_id "
            "JOIN jobs_runs r ON r.id::text = f.target_run_id "
            "WHERE f.state = 'fired' AND s.target_type IN ('job', 'mv') AND f.fired_at < %s "
            "AND r.state IN ('succeeded', 'failed', 'cancelled') LIMIT 200",
            now - ORPHAN_AFTER,
        )
    except Exception:  # jobs not installed
        return 0
    n = 0
    for r in rows:
        evt = {"target_type": "job", "run_id": r["target_run_id"], "state": r["state"],
               "started_at": r["started_at"], "finished_at": r["finished_at"], "error": r["error"]}
        if await handle_finished(ctx, evt):
            n += 1
    return n


async def known_run_ids(ctx: Any, run_ids: list[str]) -> set[str]:
    rows = await ctx.db.fetch(
        "SELECT target_run_id FROM schedules_fires WHERE state = 'fired' AND target_run_id = ANY(%s)", run_ids
    )
    return {r["target_run_id"] for r in rows}
