"""Heat rating: pure functions, no I/O.

hot      reads_7d  >= hot_reads_7d            (default 25)
warm     reads_30d >= warm_reads_30d          (default 5)
cool     last read within cool_days           (default 30)
cold     last read within cold_days           (default 90)
dormant  anything older, or never read while the usage history already covers cold_days

An object that was never read, when the usage history is shorter than cold_days, is only `cold`: we cannot prove
it dormant yet (`history_limited`).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

RATINGS = ("hot", "warm", "cool", "cold", "dormant")


def days_since(ts: datetime | None, now: datetime) -> float | None:
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return max((now - ts).total_seconds() / 86400.0, 0.0)


def rate(reads_7d: int, reads_30d: int, idle_days: float | None, history_days: float,
         cfg: dict[str, Any]) -> tuple[str, bool]:
    """-> (rating, history_limited). `idle_days` is None when the object was never read."""
    if reads_7d >= cfg["hot_reads_7d"] and reads_7d > 0:
        return "hot", False
    if reads_30d >= cfg["warm_reads_30d"] and reads_30d > 0:
        return "warm", False
    if idle_days is not None:
        if idle_days <= cfg["cool_days"]:
            return "cool", False
        if idle_days <= cfg["cold_days"]:
            return "cold", False
        return "dormant", False
    if history_days >= cfg["cold_days"]:
        return "dormant", False
    return "cold", True


def effective_idle_days(idle_days: float | None, history_days: float) -> float:
    """Idle days used for cleanup: a never-read object has been idle for at least the observed history."""
    return history_days if idle_days is None else idle_days
