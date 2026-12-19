"""Pure calendar logic: cron expansion, conflict sweep, periodic-run detection."""

from __future__ import annotations

import statistics
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter

MAX_OCCURRENCES = 200_000  # hard ceiling on raw expansion (protects the API)
COLLAPSE_OVER = 500  # a schedule with more occurrences than this in range is summarised per hour
DEFAULT_DURATION_S = 300


class TooManyOccurrences(Exception):
    pass


def get_tz(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return ZoneInfo("UTC")


def expand_cron(cron: str, tz: str | None, start: datetime, end: datetime, limit: int) -> list[datetime]:
    """UTC instants in [start, end) at which `cron` (in `tz`) fires; TooManyOccurrences past `limit`."""
    if not croniter.is_valid(cron):
        return []
    z = get_tz(tz)
    # croniter returns strictly-after, so begin 1s before start.
    it = croniter(cron, (start - timedelta(seconds=1)).astimezone(z))
    out: list[datetime] = []
    while True:
        t = it.get_next(datetime).astimezone(UTC)
        if t >= end:
            return out
        out.append(t)
        if len(out) > limit:
            raise TooManyOccurrences


def _utc(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=UTC)


_FIRE_STATE = {
    "fired": "fired", "succeeded": "succeeded", "failed": "failed", "skipped": "skipped", "cancelled": "skipped",
}


def build_occurrences(
    schedules: Iterable[dict[str, Any]],
    fires: Iterable[dict[str, Any]],
    start: datetime,
    end: datetime,
    now: datetime,
    cap: int | None = None,
    collapse_over: int | None = None,
) -> list[dict[str, Any]]:
    """Expand schedules into occurrences. With `collapse_over`, a schedule that fires more often than that in
    the window is replaced by per-(hour, state) summary items carrying `count` and `collapsed: True`."""
    fmap: dict[tuple[Any, datetime], dict[str, Any]] = {}
    for f in fires:
        fmap[(str(f["schedule_id"]), _utc(f["scheduled_for"]))] = f
    cap = MAX_OCCURRENCES if cap is None else cap
    out: list[dict[str, Any]] = []
    total = 0
    for s in schedules:
        mine: list[dict[str, Any]] = []
        sid = str(s["id"])
        dur = int(s.get("est_duration_s") or DEFAULT_DURATION_S)
        created = s.get("created_at")
        for t in expand_cron(s["cron"], s.get("timezone"), start, end, cap):
            if created is not None and t < _utc(created).replace(second=0, microsecond=0):
                continue
            f = fmap.get((sid, t))
            if f is not None:
                state = _FIRE_STATE.get(f.get("state") or "", "fired")
                d = f.get("duration_s")
                length = float(d) if d else dur
            elif t > now:
                state, length = "planned", dur
            else:
                state, length = "skipped", dur  # past slot with no fire record: missed
            mine.append({
                "schedule_id": sid, "name": s["name"], "target_type": s["target_type"],
                "start": t, "end": t + timedelta(seconds=length), "state": state,
            })
            total += 1
            if total > cap:
                raise TooManyOccurrences
        if collapse_over is not None and len(mine) > collapse_over:
            mine = _collapse_hourly(mine)
        out.extend(mine)
    out.sort(key=lambda o: (o["start"], o["name"]))
    return out


def _collapse_hourly(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[datetime, str], dict[str, Any]] = {}
    for o in items:
        h = o["start"].replace(minute=0, second=0, microsecond=0)
        g = groups.get((h, o["state"]))
        if g is None:
            groups[(h, o["state"])] = {
                "schedule_id": o["schedule_id"], "name": o["name"], "target_type": o["target_type"],
                "start": h, "end": h + timedelta(hours=1), "state": o["state"], "count": 1, "collapsed": True,
            }
        else:
            g["count"] += 1
    return list(groups.values())


def find_conflicts(occurrences: Iterable[dict[str, Any]], min_concurrency: int = 3) -> list[dict[str, Any]]:
    """Maximal windows where >= min_concurrency intervals overlap. Ends sort before starts at equal instants."""
    events: list[tuple[datetime, int, dict[str, Any]]] = []
    for o in occurrences:
        if o["state"] == "skipped" or o["end"] <= o["start"]:
            continue
        events.append((o["start"], 1, o))
        events.append((o["end"], 0, o))
    events.sort(key=lambda e: (e[0], e[1]))
    active: dict[int, dict[str, Any]] = {}
    out: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for t, kind, o in events:
        if kind == 1:
            active[id(o)] = o
        else:
            active.pop(id(o), None)
        n = len(active)
        if n >= min_concurrency:
            if cur is None:
                cur = {"start": t, "peak": 0, "members": {}}
            cur["peak"] = max(cur["peak"], n)
            for a in active.values():
                cur["members"][(a["schedule_id"], a["start"])] = a
            cur["end"] = t
        elif cur is not None:
            cur["end"] = t
            out.append(_finish(cur))
            cur = None
    if cur is not None:
        out.append(_finish(cur))
    return out


def _finish(cur: dict[str, Any]) -> dict[str, Any]:
    members = cur["members"].values()
    ids = sorted({m["schedule_id"] for m in members})
    names = sorted({m["name"] for m in members})
    return {"start": cur["start"], "end": cur["end"], "concurrency": cur["peak"],
            "schedule_ids": ids, "names": names}


def suggest_cron(interval_s: float, times: list[datetime]) -> str | None:
    """Best-effort cron for a steady interval; `times` are the observed run starts (UTC)."""
    if interval_s < 60 or not times:
        return None
    mins = int(round(interval_s / 60))
    minute = int(statistics.median(t.minute for t in times))
    if mins < 60:
        return f"*/{mins} * * * *" if 60 % mins == 0 else None
    hours, rem = divmod(mins, 60)
    if rem:
        return None
    hour = int(statistics.median(t.hour for t in times))
    if hours == 1:
        return f"{minute} * * * *"
    if hours < 24:
        return f"{minute} */{hours} * * *" if 24 % hours == 0 else None
    if hours == 24:
        return f"{minute} {hour} * * *"
    if hours == 168:
        dow = int(statistics.median(((t.weekday() + 1) % 7) for t in times))
        return f"{minute} {hour} * * {dow}"
    return None


def detect_periodic(rows: Iterable[dict[str, Any]], min_runs: int = 5, tolerance: float = 0.10) -> list[dict[str, Any]]:
    """rows: {fingerprint, user_name, source, sql, ts}. Group by (fingerprint, user, source); periodic when the
    gap standard deviation is under `tolerance` of the median gap."""
    groups: dict[tuple[str, str | None, str | None], list[dict[str, Any]]] = {}
    for r in rows:
        if not r.get("fingerprint") or r.get("ts") is None:
            continue
        groups.setdefault((r["fingerprint"], r.get("user_name"), r.get("source")), []).append(r)
    out: list[dict[str, Any]] = []
    for (fp, user, source), items in groups.items():
        if len(items) < min_runs:
            continue
        items.sort(key=lambda r: r["ts"])
        times = [_utc(r["ts"]) for r in items]
        gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:], strict=False)]
        med = statistics.median(gaps)
        if med < 60 or statistics.pstdev(gaps) >= tolerance * med:
            continue
        out.append({
            "fingerprint": fp, "interval_s": int(round(med)), "suggested_cron": suggest_cron(med, times),
            "sample_sql": items[-1].get("sql"), "user": user, "source": source, "runs": len(items),
            "last_run": times[-1],
        })
    out.sort(key=lambda d: (-d["runs"], d["fingerprint"]))
    return out
