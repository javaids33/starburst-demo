"""Cron parsing/validation (5-field, croniter + zoneinfo)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter

MIN_INTERVAL_S = 60


class CronError(ValueError):
    pass


def get_tz(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as e:
        raise CronError(f"unknown timezone {name!r}") from e


def next_after(cron: str, tz: str, after: datetime) -> datetime:
    """Next occurrence strictly after `after` (aware), evaluated in `tz`, returned in UTC."""
    z = get_tz(tz)
    base = after.astimezone(z)
    return croniter(cron, base).get_next(datetime).astimezone(UTC)


def upcoming(cron: str, tz: str, after: datetime, n: int) -> list[datetime]:
    z = get_tz(tz)
    it = croniter(cron, after.astimezone(z))
    return [it.get_next(datetime).astimezone(UTC) for _ in range(n)]


def validate(cron: str, tz: str = "UTC") -> None:
    """Raise CronError for invalid expressions, non 5-field forms, unknown tz, or intervals under 1 minute."""
    fields = (cron or "").split()
    if len(fields) != 5:
        raise CronError("cron must have exactly 5 fields (minute hour day month weekday)")
    if not croniter.is_valid(cron):
        raise CronError(f"invalid cron expression {cron!r}")
    get_tz(tz)
    now = datetime.now(UTC)
    occ = upcoming(cron, tz, now, 6)
    for a, b in zip(occ, occ[1:], strict=False):
        if b - a < timedelta(seconds=MIN_INTERVAL_S):
            raise CronError("schedule interval must be at least 1 minute")
