"""Trigger storage, change detection (query events + snapshot polling) and firing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from console_api.core import sqlsafe, watermark
from console_api.core.tags import console_tags

CONSUMER = "event_triggers"
TARGET_TYPES = ("job", "dag", "mv")
SOURCE = "console-internal"
SETTLE_S = 15.0  # a polled snapshot younger than this is re-checked next poll (its query event may still be in flight)


class TriggerError(ValueError):
    pass


class DuplicateTrigger(TriggerError):
    pass


def norm_fqn(value: str) -> str:
    try:
        parts = sqlsafe.split_fqn(sqlsafe.strip_meta_suffix(value.strip())[0])
    except ValueError as e:
        raise TriggerError(str(e)) from e
    if len(parts) != 3:
        raise TriggerError("watch_fqn must be catalog.schema.table")
    return sqlsafe.fqn(*parts)


def stable_tag(target_type: str, target_id: Any) -> str:
    return f"{target_type}:{target_id}"


def _now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------- CRUD


async def create(ctx: Any, body: dict[str, Any], owner: str | None) -> dict[str, Any]:
    if body["target_type"] not in TARGET_TYPES:
        raise TriggerError(f"target_type must be one of {', '.join(TARGET_TYPES)}")
    fqn = norm_fqn(body["watch_fqn"])
    dup = await ctx.db.fetchval(
        "SELECT id FROM event_triggers_triggers WHERE target_type = %s AND target_id = %s AND watch_fqn = %s",
        body["target_type"], str(body["target_id"]), fqn,
    )
    if dup:
        raise DuplicateTrigger("a trigger for this target and table already exists")
    baseline = await latest_snapshot(ctx, fqn)  # existing history must not fire the trigger
    row = await ctx.db.fetchrow(
        "INSERT INTO event_triggers_triggers (target_type, target_id, watch_fqn, debounce_s, last_snapshot_id, "
        "enabled, owner) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *",
        body["target_type"], str(body["target_id"]), fqn, body.get("debounce_s", 60),
        baseline[0] if baseline else None, body.get("enabled", True), owner,
    )
    return row  # type: ignore[no-any-return]


async def patch(ctx: Any, row: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    sets, args = [], []
    for k in ("debounce_s", "enabled"):
        if body.get(k) is not None:
            sets.append(f"{k} = %s")
            args.append(body[k])
    if body.get("enabled") is False:
        sets.append("pending_since = NULL")
    if not sets:
        return row
    out = await ctx.db.fetchrow(
        f"UPDATE event_triggers_triggers SET {', '.join(sets)} WHERE id = %s RETURNING *", *args, row["id"]
    )
    return out or row


# ---------------------------------------------------------------- snapshots


async def latest_snapshot(ctx: Any, fqn: str) -> tuple[int, datetime | None] | None:
    """(snapshot_id, committed_at) of the newest snapshot, or None (no Trino, not Iceberg, empty, error)."""
    if ctx.trino is None:
        return None
    try:
        cat, sch, tbl = sqlsafe.split_fqn(fqn)
        sql = (f"SELECT snapshot_id, committed_at FROM {sqlsafe.meta_table(cat, sch, tbl, 'snapshots')} "
               "ORDER BY committed_at DESC LIMIT 1")
        res = await ctx.trino.execute(sql, source=SOURCE, client_tags=console_tags("internal"), max_rows=1,
                                      timeout_s=30)
    except Exception as e:
        ctx.log.debug("snapshot poll failed for %s: %s", fqn, e)
        return None
    if res.error or not res.rows:
        return None
    sid, ts = res.rows[0][0], res.rows[0][1]
    if isinstance(ts, str):
        try:
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            ts = None
    if isinstance(ts, datetime) and ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return int(sid), ts


# ---------------------------------------------------------------- detection


def _canon(out: Any) -> str:
    try:
        return sqlsafe.fqn(*sqlsafe.split_fqn(str(out))[:3]) if out else ""
    except ValueError:
        return ""


async def consume_events(ctx: Any, now: datetime | None = None) -> int:
    """Watermark pass: mark triggers pending when a non-protected query wrote the watched table."""
    now = now or _now()
    triggers = await ctx.db.fetch("SELECT * FROM event_triggers_triggers WHERE enabled")
    by_fqn: dict[str, list[dict[str, Any]]] = {}
    for t in triggers:
        by_fqn.setdefault(t["watch_fqn"], []).append(t)
    marked = 0
    async with watermark.batch(ctx, CONSUMER, limit=500) as rows:
        for ev in rows:
            if ev.get("state") not in (None, "FINISHED"):
                continue
            out = ev.get("output_table")
            for t in by_fqn.get(_canon(out), []):
                tags = set(ev.get("client_tags") or [])
                if stable_tag(t["target_type"], t["target_id"]) in tags:
                    await _absorb_own_write(ctx, t)
                    continue
                await ctx.db.execute(
                    "UPDATE event_triggers_triggers SET pending_since = %s WHERE id = %s", now, t["id"]
                )
                marked += 1
    return marked


async def _absorb_own_write(ctx: Any, t: dict[str, Any]) -> None:
    """The target itself wrote the table: move the baseline past its snapshot so polling does not retrigger."""
    snap = await latest_snapshot(ctx, t["watch_fqn"])
    if snap:
        await ctx.db.execute(
            "UPDATE event_triggers_triggers SET last_snapshot_id = %s WHERE id = %s", snap[0], t["id"]
        )


async def poll_snapshots(ctx: Any, now: datetime | None = None) -> int:
    """Detect writes made outside Trino (or unseen by the listener) from $snapshots."""
    now = now or _now()
    triggers = await ctx.db.fetch("SELECT * FROM event_triggers_triggers WHERE enabled")
    marked = 0
    cache: dict[str, tuple[int, datetime | None] | None] = {}
    for t in triggers:
        fqn = t["watch_fqn"]
        if fqn not in cache:
            cache[fqn] = await latest_snapshot(ctx, fqn)
        snap = cache[fqn]
        if snap is None:
            continue
        sid, committed = snap
        if t["last_snapshot_id"] is None:  # first sight: baseline only
            await ctx.db.execute(
                "UPDATE event_triggers_triggers SET last_snapshot_id = %s WHERE id = %s", sid, t["id"]
            )
            continue
        if sid == t["last_snapshot_id"]:
            continue
        if committed is not None and now - committed < timedelta(seconds=SETTLE_S):
            continue  # let the query event (and loop-protection) arrive first; seen again next poll
        await ctx.db.execute(
            "UPDATE event_triggers_triggers SET last_snapshot_id = %s, "
            "pending_since = COALESCE(pending_since, %s) WHERE id = %s",
            sid, now, t["id"],
        )
        marked += 1
    return marked


# ---------------------------------------------------------------- firing


async def fire_due(ctx: Any, now: datetime | None = None) -> int:
    now = now or _now()
    due = await ctx.db.fetch(
        "SELECT * FROM event_triggers_triggers WHERE enabled AND pending_since IS NOT NULL "
        "AND pending_since + make_interval(secs => debounce_s) <= %s",
        now,
    )
    fired = 0
    for t in due:
        if await fire(ctx, t, now):
            fired += 1
    return fired


async def fire(ctx: Any, t: dict[str, Any], now: datetime | None = None) -> bool:
    now = now or _now()
    # claim: clear pending first so a restart or a second pass cannot fire the same change twice
    claimed = await ctx.db.fetchrow(
        "UPDATE event_triggers_triggers SET pending_since = NULL WHERE id = %s AND pending_since IS NOT NULL "
        "RETURNING id", t["id"],
    )
    if claimed is None:
        return False
    snap = await latest_snapshot(ctx, t["watch_fqn"])
    snapshot_id = snap[0] if snap else t["last_snapshot_id"]
    # Targets (jobs, DAGs) reject params they have not declared, so fire with none; the snapshot is
    # recorded on the trigger and published on the bus instead.
    params: dict[str, Any] = {}
    fn = ctx.registry.get("schedule_target", t["target_type"])
    try:
        if fn is None:
            raise TriggerError(f"target type {t['target_type']!r} is not installed")
        run_id = await fn(ctx, t["target_id"], params, "data")
    except Exception as e:
        ctx.log.warning("event trigger %s failed to fire: %s", t["id"], e)
        await ctx.db.execute(
            "UPDATE event_triggers_triggers SET pending_since = %s, last_error = %s WHERE id = %s",
            now, str(e)[:500], t["id"],
        )
        return False
    await ctx.db.execute(
        "UPDATE event_triggers_triggers SET last_fired_at = %s, last_run_id = %s, last_error = NULL, "
        "last_snapshot_id = COALESCE(%s, last_snapshot_id) WHERE id = %s",
        now, str(run_id) if run_id is not None else None, snapshot_id, t["id"],
    )
    try:
        ctx.bus.publish("event_trigger.fired", {"trigger_id": str(t["id"]), "target_type": t["target_type"],
                                                "target_id": t["target_id"], "run_id": run_id,
                                                "snapshot_id": snapshot_id})
    except Exception:
        pass
    return True


async def tick(ctx: Any, poll: bool, now: datetime | None = None) -> None:
    await consume_events(ctx, now)
    if poll:
        await poll_snapshots(ctx, now)
    await fire_due(ctx, now)
