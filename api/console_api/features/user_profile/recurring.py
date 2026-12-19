"""Recurring-query detection (pure functions; SQL lives in the router)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

RECURRING_TYPES = ("SELECT", "INSERT", "CTAS", "MERGE")


def is_daily(day_counts: dict[date, int], days: int, today: date) -> bool:
    """daily = active_days >= 0.6*days AND runs on >= 5 of the last 7 days."""
    active = sum(1 for n in day_counts.values() if n > 0)
    last7 = sum(1 for i in range(7) if day_counts.get(today - timedelta(days=i), 0) > 0)
    return active >= 0.6 * days and last7 >= 5


def build_item(row: dict[str, Any], day_counts: dict[date, int], days: int, today: date) -> dict[str, Any]:
    series = [day_counts.get(today - timedelta(days=days - 1 - i), 0) for i in range(days)]
    hour = int(row["median_hour"]) if row.get("median_hour") is not None else 0
    return {
        "fingerprint": row["fingerprint"],
        "sample_sql": row["sample_sql"],
        "runs": int(row["runs"]),
        "active_days": sum(1 for n in day_counts.values() if n > 0),
        "last_run": row["last_run"].isoformat() if row.get("last_run") else None,
        "median_hour": hour,
        "avg_wall_s": float(row["avg_wall_s"] or 0),
        "cpu_s_total": float(row["cpu_s_total"] or 0),
        "daily": is_daily(day_counts, days, today),
        "series": series,
        "suggested_cron": f"0 {hour} * * *",
    }
