"""Overview panels computed from query_events_completed (internal rows excluded). Read-only, no tables.

Every SQL statement carries a `-- obs:<panel>` tag so tests can script them.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from console_api.core.timeparse import parse_since

MAX_RANGE_DAYS = 31
TOP_N = 10

# Platform self-traffic (tuning advisor, scheduler, UI...) is sent with a `console-` source prefix.
_PLATFORM_FILTER = " AND coalesce(source, '') NOT LIKE 'console-%%'"


def _scoped(sql: str, exclude_platform: bool) -> str:
    return sql.replace("/*SCOPE*/", _PLATFORM_FILTER if exclude_platform else "")


_BASE = "FROM query_events_completed WHERE NOT internal AND end_time >= %s/*SCOPE*/"

KPI_SQL = (
    "-- obs:kpis\n"
    "SELECT count(*) AS queries, "
    "count(*) FILTER (WHERE state = 'FAILED') AS failed, "
    "count(DISTINCT user_name) AS active_users, "
    "percentile_cont(0.5) WITHIN GROUP (ORDER BY wall_s) AS p50_wall_s, "
    "percentile_cont(0.95) WITHIN GROUP (ORDER BY wall_s) AS p95_wall_s "
    f"{_BASE}"
)

HOURLY_SQL = (
    "-- obs:hourly\n"
    "SELECT date_trunc('hour', end_time) AS bucket, coalesce(state, 'UNKNOWN') AS state, count(*) AS queries "
    f"{_BASE} GROUP BY 1, 2 ORDER BY 1, 2"
)

ERRORS_SQL = (
    "-- obs:errors\n"
    "SELECT coalesce(error_code, 'UNKNOWN') AS error_code, coalesce(error_type, 'UNKNOWN') AS error_type, "
    "count(*) AS count "
    f"{_BASE} AND state = 'FAILED' GROUP BY 1, 2 ORDER BY count DESC, error_code LIMIT {TOP_N}"
)

USERS_SQL = (
    "-- obs:users\n"
    "SELECT coalesce(user_name, 'unknown') AS user_name, coalesce(sum(cpu_s), 0) AS cpu_s, count(*) AS queries "
    f"{_BASE} GROUP BY 1 ORDER BY cpu_s DESC, user_name LIMIT {TOP_N}"
)

SOURCES_SQL = (
    "-- obs:sources\n"
    "SELECT coalesce(source, 'unknown') AS source, count(*) AS queries, "
    "count(*) FILTER (WHERE state = 'FAILED') AS failed "
    f"{_BASE} GROUP BY 1 ORDER BY queries DESC, source LIMIT {TOP_N}"
)

RECENT_FAILURES_SQL = (
    "-- obs:recent_failures\n"
    "SELECT query_id, user_name, source, error_code, failure_message, end_time, wall_s, "
    "left(sql, 500) AS sql "
    f"{_BASE} AND state = 'FAILED' ORDER BY end_time DESC LIMIT {TOP_N}"
)


def _iso(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.isoformat()
    return str(v)


def _float(v: Any) -> float | None:
    return None if v is None else float(v)


def _hour_floor(dt: datetime) -> datetime:
    return dt.replace(minute=0, second=0, microsecond=0)


def _hourly_series(rows: list[dict[str, Any]], start: datetime, end: datetime) -> list[dict[str, Any]]:
    """Gap-filled hourly buckets from start to end (inclusive); each has total, failed and by_state."""
    by_bucket: dict[datetime, dict[str, int]] = {}
    for r in rows:
        b = r["bucket"]
        if b.tzinfo is None:
            b = b.replace(tzinfo=UTC)
        by_bucket.setdefault(b, {})[str(r["state"])] = int(r["queries"])
    out: list[dict[str, Any]] = []
    cur = _hour_floor(start)
    last = _hour_floor(end)
    while cur <= last:
        counts = by_bucket.get(cur, {})
        out.append(
            {
                "bucket": cur.isoformat(),
                "total": sum(counts.values()),
                "failed": counts.get("FAILED", 0),
                "by_state": counts,
            }
        )
        cur += timedelta(hours=1)
    return out


async def build_overview(
    ctx: Any, since: str, now: datetime | None = None, exclude_platform: bool = True
) -> dict[str, Any]:
    """Raises ValueError for an unparseable or too-long range."""
    now = now or datetime.now(UTC)
    try:
        start = parse_since(since, now=now)
    except OverflowError as e:
        raise ValueError(f"invalid range {since!r}") from e
    if start > now or now - start > timedelta(days=MAX_RANGE_DAYS):
        raise ValueError(f"invalid range {since!r}")
    db = ctx.db
    kpi = (await db.fetch(_scoped(KPI_SQL, exclude_platform), start)) or [{}]
    k = kpi[0]
    queries = int(k.get("queries") or 0)
    failed = int(k.get("failed") or 0)
    hourly = await db.fetch(_scoped(HOURLY_SQL, exclude_platform), start)
    errors = await db.fetch(_scoped(ERRORS_SQL, exclude_platform), start)
    users = await db.fetch(_scoped(USERS_SQL, exclude_platform), start)
    sources = await db.fetch(_scoped(SOURCES_SQL, exclude_platform), start)
    recent = await db.fetch(_scoped(RECENT_FAILURES_SQL, exclude_platform), start)

    return {
        "since": since,
        "exclude_platform": exclude_platform,
        "from": start.isoformat(),
        "to": now.isoformat(),
        "kpis": {
            "queries": queries,
            "failed": failed,
            "failure_rate": (failed / queries) if queries else None,
            "p50_wall_s": _float(k.get("p50_wall_s")),
            "p95_wall_s": _float(k.get("p95_wall_s")),
            "active_users": int(k.get("active_users") or 0),
        },
        "queries_per_hour": _hourly_series(hourly, start, now),
        "top_error_codes": [
            {"error_code": r["error_code"], "error_type": r["error_type"], "count": int(r["count"])} for r in errors
        ],
        "top_users": [
            {"user_name": r["user_name"], "cpu_s": float(r["cpu_s"] or 0), "queries": int(r["queries"])} for r in users
        ],
        "top_sources": [
            {"source": r["source"], "queries": int(r["queries"]), "failed": int(r["failed"])} for r in sources
        ],
        "recent_failures": [
            {
                "query_id": r["query_id"],
                "user_name": r["user_name"],
                "source": r["source"],
                "error_code": r["error_code"],
                "failure_message": r["failure_message"],
                "end_time": _iso(r["end_time"]),
                "wall_s": _float(r["wall_s"]),
                "sql": r["sql"],
            }
            for r in recent
        ],
    }
