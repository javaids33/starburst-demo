# ruff: noqa: E501
"""Shared read-side helpers: windows, ISO formatting, team resolution, safe optional-source reads."""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

log = logging.getLogger("console.platform_metrics")

MAX_DAYS = 400
HOUR_BUCKET_MAX_DAYS = 3  # up to this many days charts bucket by hour, beyond it by day
H = "(hour AT TIME ZONE 'UTC')"  # timestamp without tz; date_trunc(<bucket>, H)


def clamp_days(days: float | int | None, default: int = 7) -> float:
    d = float(days if days is not None else default)
    return min(max(d, 0.25), MAX_DAYS)


def since_of(days: float, now: datetime | None = None) -> datetime:
    return ((now or datetime.now(UTC)) - timedelta(days=days)).replace(minute=0, second=0, microsecond=0)


def bucket_of(days: float) -> str:
    return "hour" if days <= HOUR_BUCKET_MAX_DAYS else "day"


def iso(dt: Any) -> str | None:
    if dt is None:
        return None
    if isinstance(dt, datetime):
        return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return str(dt)


def label(dt: Any, bucket: str) -> str:
    """Short x-axis label."""
    s = iso(dt) or ""
    return s[:13].replace("T", " ") + ":00" if bucket == "hour" else s[:10]


def ratio(a: float | int | None, b: float | int | None) -> float | None:
    return None if not b else round(float(a or 0) / float(b), 6)


def num(v: Any, nd: int = 3) -> float:
    return round(float(v or 0), nd)


async def team_map(ctx: Any, users: list[str]) -> dict[str, str]:
    """user -> team through the teams feature's resolution rules; 'Unassigned' when nothing matches."""
    out = dict.fromkeys(users, "Unassigned")
    svc = ctx.registry.service("teams") if getattr(ctx, "registry", None) else None
    try:
        if svc is not None:
            from console_api.features.teams.resolution import resolve

            state = await svc.load_state()
            for u in users:
                out[u] = resolve(state, user=u, groups=[], client_tags=[], source=None, catalog=None, client_info=None) or "Unassigned"
            return out
    except Exception:
        log.warning("team resolution failed; falling back to teams_members", exc_info=True)
    try:
        rows = await ctx.db.fetch("SELECT user_name, team_name FROM teams_user_team")
        for r in rows:
            if r["user_name"] in out:
                out[r["user_name"]] = r["team_name"]
    except Exception:
        pass
    return out


def reduce_by(rows: list[dict[str, Any]], key_of: Any, sum_cols: tuple[str, ...]) -> list[dict[str, Any]]:
    """Group rows by key_of(row), summing the numeric columns, and keep the distinct member list."""
    acc: dict[str, dict[str, Any]] = {}
    members: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        k = key_of(r)
        a = acc.setdefault(k, {"key": k, **dict.fromkeys(sum_cols, 0)})
        for c in sum_cols:
            a[c] += r.get(c) or 0
        members[k].add(r.get("user_name") or "")
    for k, a in acc.items():
        a["members"] = len(members[k] - {""})
    return list(acc.values())


async def optional(coro: Any, default: Any = None) -> Any:
    """Await a read of another feature's table; None/default when that feature is not installed."""
    try:
        return await coro
    except Exception as e:  # undefined_table etc.
        log.info("optional source unavailable: %s", e)
        return default
