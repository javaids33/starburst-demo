"""Pure SLA evaluation (no I/O), driven by an injectable clock."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

AT_RISK_FRACTION = 0.8


def _local_instant(d: Any, t: time, tz: ZoneInfo) -> datetime:
    """Wall-clock (date, time) in tz as an aware UTC instant. DST gaps/overlaps resolve via fold=0."""
    return datetime(d.year, d.month, d.day, t.hour, t.minute, t.second, tzinfo=tz).astimezone(UTC)


def _day_start(d: Any, tz: ZoneInfo) -> datetime:
    return _local_instant(d, time(0, 0), tz)


def evaluate_max_age(
    last_updated: datetime | None, max_age_minutes: int, now: datetime
) -> tuple[str, datetime | None]:
    if last_updated is None:
        return "unknown", None
    due = last_updated + timedelta(minutes=max_age_minutes)
    age = now - last_updated
    limit = timedelta(minutes=max_age_minutes)
    if age > limit:
        return "breached", due
    if age >= limit * AT_RISK_FRACTION:
        return "at_risk", due
    return "ok", due


def evaluate_daily_by(
    last_updated: datetime | None, deadline: time, tz_name: str, grace_minutes: int, now: datetime
) -> tuple[str, datetime | None]:
    """Data must land on the deadline's local calendar day, by the deadline (+ grace).

    The latest deadline instant is today's (local) when already reached, else yesterday's. Breached once
    now > deadline + grace with no update since that deadline day's local midnight; the breach persists
    across later deadlines until data arrives. Before the next deadline, at_risk in the last 20% of the
    midnight->deadline span when nothing arrived yet today.
    """
    if last_updated is None:
        return "unknown", None
    tz = ZoneInfo(tz_name)
    local_now = now.astimezone(tz)
    today = local_now.date()
    today_due = _local_instant(today, deadline, tz)
    if now >= today_due:
        latest_date, latest = today, today_due
    else:
        latest_date = today - timedelta(days=1)
        latest = _local_instant(latest_date, deadline, tz)
    satisfied = last_updated >= _day_start(latest_date, tz)
    if not satisfied:
        if now > latest + timedelta(minutes=grace_minutes):
            return "breached", latest
        return "at_risk", latest
    if now < today_due:
        start = _day_start(today, tz)
        if last_updated < start and now >= start + (today_due - start) * AT_RISK_FRACTION:
            return "at_risk", today_due
        return "ok", today_due
    return "ok", _local_instant(today + timedelta(days=1), deadline, tz)


def evaluate(sla: dict[str, Any], last_updated: datetime | None, now: datetime) -> tuple[str, datetime | None]:
    if last_updated is not None and last_updated.tzinfo is None:
        last_updated = last_updated.replace(tzinfo=UTC)
    if sla["kind"] == "max_age":
        return evaluate_max_age(last_updated, int(sla["max_age_minutes"]), now)
    dl = sla["deadline_time"]
    if isinstance(dl, str):
        dl = time.fromisoformat(dl)
    return evaluate_daily_by(last_updated, dl, sla.get("tz") or "UTC", int(sla.get("grace_minutes") or 0), now)
