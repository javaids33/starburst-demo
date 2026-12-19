"""/api/v1/user_profile: per-user workload profile and personal recurring queries."""

from __future__ import annotations

import time
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, is_admin

from .recurring import RECURRING_TYPES, build_item

router = APIRouter()

_CACHE: dict[tuple[Any, ...], tuple[float, Any]] = {}
_TTL = 60.0

BASE = "NOT internal AND end_time >= %s"


async def cached(key: tuple[Any, ...], fn: Any) -> Any:
    now = time.monotonic()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < _TTL:
        return hit[1]
    val = await fn()
    if len(_CACHE) > 500:
        _CACHE.clear()
    _CACHE[key] = (now, val)
    return val


def clear_cache() -> None:
    _CACHE.clear()


def _since(since: str | None, default_days: int = 30) -> datetime:
    if not since:
        return datetime.now(UTC) - timedelta(days=default_days)
    from console_api.core.timeparse import parse_since

    try:
        return parse_since(since)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


def _guard(ctx: Ctx, caller: str, target: str) -> None:
    if target != str(caller) and not is_admin(caller, ctx.settings):
        raise HTTPException(403, "you can only view your own profile")


def _f(v: Any) -> float:
    return float(v) if v is not None else 0.0


def _i(v: Any) -> int:
    return int(v) if v is not None else 0


def _iso(v: Any) -> Any:
    return v.isoformat() if isinstance(v, (datetime, date)) else v


async def _has_view(ctx: Ctx, name: str) -> bool:
    try:
        return bool(await ctx.db.fetchval("SELECT to_regclass(%s) IS NOT NULL", name))
    except Exception:
        return False


@router.get("/users")
@router.get("/users/")
async def list_users(
    since: str | None = None,
    q: str | None = None,
    workload: str | None = None,
    ctx: Ctx = Depends(get_ctx),
    caller: str = Depends(current_user),
) -> dict[str, Any]:
    start = _since(since)
    only = None if is_admin(caller, ctx.settings) else str(caller)
    has_wl = await _has_view(ctx, "workload_classifier_v")

    async def run() -> list[dict[str, Any]]:
        wl_col = "mode() WITHIN GROUP (ORDER BY w.workload_type)" if has_wl else "NULL::text"
        wl_col += " AS workload_type, "
        wl_join = "LEFT JOIN workload_classifier_v w ON w.query_id = e.query_id " if has_wl else ""
        rows = await ctx.db.fetch(
            "SELECT user_name AS \"user\", count(*)::bigint AS queries, coalesce(sum(cpu_s), 0) AS cpu_s, "
            "coalesce(sum(wall_s), 0) AS wall_s, coalesce(sum(physical_input_bytes), 0)::bigint AS scan_bytes, "
            "avg((state = 'FAILED')::int) AS failure_rate, max(end_time) AS last_seen, "
            f"{wl_col}mode() WITHIN GROUP (ORDER BY source) AS top_source "
            f"FROM query_events_completed e {wl_join}WHERE {BASE} AND user_name IS NOT NULL "
            "AND (%s::text IS NULL OR user_name = %s) "
            "AND (%s::text IS NULL OR user_name ILIKE '%%' || %s || '%%') "
            "GROUP BY user_name ORDER BY queries DESC, user_name",
            start, only, only, q, q,
        )
        return [
            {
                "user": r["user"],
                "queries": _i(r["queries"]),
                "cpu_s": _f(r["cpu_s"]),
                "wall_s": _f(r["wall_s"]),
                "scan_bytes": _i(r["scan_bytes"]),
                "failure_rate": _f(r["failure_rate"]),
                "last_seen": _iso(r["last_seen"]),
                "top_source": r["top_source"],
                "workload_type": r["workload_type"],
            }
            for r in rows
        ]

    items = await cached(("users", start.date(), q, only, has_wl), run)
    if workload:
        items = [i for i in items if (i["workload_type"] or "unclassified") == workload]
    return {"items": items, "total": len(items)}


@router.get("/users/{user}/profile")
async def profile(
    user: str,
    days: int = Query(30, ge=1, le=365),
    ctx: Ctx = Depends(get_ctx),
    caller: str = Depends(current_user),
) -> dict[str, Any]:
    _guard(ctx, caller, user)
    start = datetime.now(UTC) - timedelta(days=days)
    has_cost = await _has_view(ctx, "cost_model_query_v")
    has_wl = await _has_view(ctx, "workload_classifier_v")

    async def run() -> dict[str, Any] | None:
        db = ctx.db
        where = f"{BASE} AND user_name = %s"
        tot = await db.fetchrow(
            "SELECT count(*)::bigint AS queries, coalesce(sum(cpu_s), 0) AS cpu_s, coalesce(sum(wall_s), 0) AS wall_s, "
            "coalesce(sum(physical_input_bytes), 0)::bigint AS scan_bytes, "
            "count(*) FILTER (WHERE state = 'FAILED')::bigint AS failed, "
            "percentile_cont(0.95) WITHIN GROUP (ORDER BY queued_s) AS p95_queued_s, "
            "percentile_cont(0.95) WITHIN GROUP (ORDER BY peak_user_memory_bytes) AS p95_peak_memory_bytes, "
            "max(end_time) AS last_seen "
            f"FROM query_events_completed WHERE {where}",
            start, user,
        )
        if not tot or not tot["queries"]:
            return None
        daily = await db.fetch(
            "SELECT (end_time AT TIME ZONE 'UTC')::date AS day, count(*)::bigint AS queries, "
            "count(*) FILTER (WHERE state = 'FAILED')::bigint AS failed, coalesce(sum(cpu_s), 0) AS cpu_s, "
            "coalesce(sum(wall_s), 0) AS wall_s "
            f"FROM query_events_completed WHERE {where} GROUP BY 1 ORDER BY 1",
            start, user,
        )
        heat = await db.fetch(
            "SELECT (extract(isodow FROM end_time AT TIME ZONE 'UTC')::int - 1) AS d, "
            "extract(hour FROM end_time AT TIME ZONE 'UTC')::int AS h, count(*)::bigint AS n "
            f"FROM query_events_completed WHERE {where} GROUP BY 1, 2",
            start, user,
        )
        matrix = [[0] * 24 for _ in range(7)]
        for r in heat:
            matrix[r["d"]][r["h"]] = _i(r["n"])
        sources = await db.fetch(
            "SELECT coalesce(source, '(none)') AS source, count(*)::bigint AS queries "
            f"FROM query_events_completed WHERE {where} GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 20",
            start, user,
        )
        fps = await db.fetch(
            "SELECT fingerprint, count(*)::bigint AS count, "
            "percentile_cont(0.5) WITHIN GROUP (ORDER BY wall_s) AS p50_wall_s, "
            "percentile_cont(0.95) WITHIN GROUP (ORDER BY wall_s) AS p95_wall_s, "
            "coalesce(sum(cpu_s), 0) AS cpu_s, (array_agg(sql ORDER BY end_time DESC))[1] AS sample_sql "
            f"FROM query_events_completed WHERE {where} AND fingerprint IS NOT NULL "
            "GROUP BY fingerprint ORDER BY count DESC, cpu_s DESC, fingerprint LIMIT 10",
            start, user,
        )
        tables = await db.fetch(
            "SELECT t AS fqn, count(*)::bigint AS queries FROM query_events_completed, "
            "LATERAL unnest(COALESCE(NULLIF(input_tables, '{}'), tables)) AS t "
            f"WHERE {where} GROUP BY t ORDER BY 2 DESC, 1 LIMIT 10",
            start, user,
        )
        errors = await db.fetch(
            "SELECT coalesce(error_code, 'UNKNOWN') AS error_code, count(*)::bigint AS count, "
            "(array_agg(failure_message ORDER BY end_time DESC))[1] AS sample_message "
            f"FROM query_events_completed WHERE {where} AND state = 'FAILED' GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 10",
            start, user,
        )
        cost = None
        if has_cost:
            row = await db.fetchrow(
                "SELECT sum(c.cost_total_usd) AS usd FROM query_events_completed e "
                "JOIN cost_model_query_v c ON c.query_id = e.query_id "
                "WHERE NOT e.internal AND e.end_time >= %s AND e.user_name = %s",
                start, user,
            )
            cost = _f(row["usd"]) if row and row["usd"] is not None else None
        mix = None
        if has_wl:
            mix = [
                {"workload_type": r["workload_type"], "queries": _i(r["queries"])}
                for r in await db.fetch(
                    "SELECT coalesce(w.workload_type, 'unclassified') AS workload_type, count(*)::bigint AS queries "
                    "FROM query_events_completed e LEFT JOIN workload_classifier_v w ON w.query_id = e.query_id "
                    "WHERE NOT e.internal AND e.end_time >= %s AND e.user_name = %s GROUP BY 1 ORDER BY 2 DESC, 1",
                    start, user,
                )
            ]
        q = _i(tot["queries"])
        return {
            "user": user,
            "days": days,
            "totals": {
                "queries": q,
                "cpu_s": _f(tot["cpu_s"]),
                "wall_s": _f(tot["wall_s"]),
                "scan_bytes": _i(tot["scan_bytes"]),
                "failed": _i(tot["failed"]),
                "failure_rate": _i(tot["failed"]) / q if q else 0.0,
                "last_seen": _iso(tot["last_seen"]),
            },
            "daily": [
                {"day": _iso(r["day"]), "queries": _i(r["queries"]), "failed": _i(r["failed"]),
                 "cpu_s": _f(r["cpu_s"]), "wall_s": _f(r["wall_s"])}
                for r in daily
            ],
            "heatmap": matrix,
            "sources": [{"source": r["source"], "queries": _i(r["queries"])} for r in sources],
            "top_fingerprints": [
                {"fingerprint": r["fingerprint"], "count": _i(r["count"]),
                 "p50_wall_s": _f(r["p50_wall_s"]), "p95_wall_s": _f(r["p95_wall_s"]),
                 "cpu_s": _f(r["cpu_s"]), "sample_sql": r["sample_sql"]}
                for r in fps
            ],
            "top_tables": [{"fqn": r["fqn"], "queries": _i(r["queries"])} for r in tables],
            "top_errors": [
                {"error_code": r["error_code"], "count": _i(r["count"]), "sample_message": r["sample_message"]}
                for r in errors
            ],
            "p95_queued_s": _f(tot["p95_queued_s"]),
            "p95_peak_memory_bytes": _f(tot["p95_peak_memory_bytes"]),
            "cost_usd": cost,
            "workload_mix": mix,
        }

    res = await cached(("profile", user, days, has_cost, has_wl), run)
    if res is None:
        raise HTTPException(404, f"no activity for user {user!r}")
    return res


@router.get("/users/{user}/queries")
async def user_queries(
    user: str,
    fingerprint: str | None = None,
    state: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    ctx: Ctx = Depends(get_ctx),
    caller: str = Depends(current_user),
) -> dict[str, Any]:
    _guard(ctx, caller, user)
    rows = await ctx.db.fetch(
        "SELECT query_id, state, source, query_type, sql, fingerprint, end_time, wall_s, cpu_s, error_code "
        "FROM query_events_completed WHERE NOT internal AND user_name = %s "
        "AND (%s::text IS NULL OR fingerprint = %s) AND (%s::text IS NULL OR state = %s) "
        "ORDER BY end_time DESC LIMIT %s",
        user, fingerprint, fingerprint, state.upper() if state else None, state.upper() if state else None, limit,
    )
    items = [{k: _iso(v) for k, v in r.items()} for r in rows]
    return {"items": items, "total": len(items)}


async def _recurring(ctx: Ctx, user: str, days: int) -> dict[str, Any]:
    async def run() -> list[dict[str, Any]]:
        start = datetime.now(UTC) - timedelta(days=days)
        where = (
            "NOT internal AND end_time >= %s AND user_name = %s AND state = 'FINISHED' "
            "AND fingerprint IS NOT NULL AND upper(query_type) = ANY(%s)"
        )
        args = (start, user, list(RECURRING_TYPES))
        agg = await ctx.db.fetch(
            "SELECT fingerprint, count(*)::bigint AS runs, max(end_time) AS last_run, "
            "percentile_disc(0.5) WITHIN GROUP "
            "(ORDER BY extract(hour FROM end_time AT TIME ZONE 'UTC')::int) AS median_hour, "
            "avg(wall_s) AS avg_wall_s, coalesce(sum(cpu_s), 0) AS cpu_s_total, "
            "(array_agg(sql ORDER BY end_time DESC))[1] AS sample_sql "
            f"FROM query_events_completed WHERE {where} GROUP BY fingerprint HAVING count(*) >= 2",
            *args,
        )
        per_day = await ctx.db.fetch(
            "SELECT fingerprint, (end_time AT TIME ZONE 'UTC')::date AS day, count(*)::bigint AS n "
            f"FROM query_events_completed WHERE {where} GROUP BY 1, 2",
            *args,
        )
        by_fp: dict[str, dict[date, int]] = {}
        for r in per_day:
            by_fp.setdefault(r["fingerprint"], {})[r["day"]] = _i(r["n"])
        today = datetime.now(UTC).date()
        items = [build_item(r, by_fp.get(r["fingerprint"], {}), days, today) for r in agg]
        items.sort(key=lambda i: (not i["daily"], -i["runs"], i["fingerprint"]))
        return items

    items = await cached(("recurring", user, days, datetime.now(UTC).date()), run)
    return {"items": items, "total": len(items)}


@router.get("/me/recurring")
async def my_recurring(
    days: int = Query(30, ge=1, le=365), ctx: Ctx = Depends(get_ctx), caller: str = Depends(current_user)
) -> dict[str, Any]:
    return await _recurring(ctx, str(caller), days)


@router.get("/users/{user}/recurring")
async def user_recurring(
    user: str,
    days: int = Query(30, ge=1, le=365),
    ctx: Ctx = Depends(get_ctx),
    caller: str = Depends(current_user),
) -> dict[str, Any]:
    _guard(ctx, caller, user)
    return await _recurring(ctx, user, days)
