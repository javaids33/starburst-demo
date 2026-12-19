"""GET /api/v1/query_history/{summary,similar/{query_id},errors/top}.

Read-only over the core `query_events` table. Internal rows (Trino Console crawls/probes) are excluded unless
`internal=true`; platform/acceptance traffic is excluded unless
`exclude_platform=false`. Time windows use COALESCE(end_time, create_time, received_at) so running queries count too.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from console_api.core.context import Ctx
from console_api.core.deps import User, current_user, get_ctx
from console_api.core.events import PLATFORM_EXCLUDE_SQL
from console_api.core.timeparse import parse_since

router = APIRouter()

TOP_N = 10
SIMILAR_LIMIT = 20
MAX_ERRORS = 100
SAMPLE_SQL_CHARS = 300
SAMPLE_MESSAGE_CHARS = 500
TS = "COALESCE(end_time, create_time, received_at)"


def _window(since: str, internal: bool, env: str | None, exclude_platform: bool = True) -> tuple[str, list[Any]]:
    """WHERE clause (without the keyword) and its args for a since window."""
    try:
        start = parse_since(since)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    clauses = [f"{TS} >= %s"]
    args: list[Any] = [start]
    if not internal:
        clauses.append("NOT internal")
    if exclude_platform:
        clauses.append(PLATFORM_EXCLUDE_SQL)
    if env:
        clauses.append("env = %s")
        args.append(env)
    return " AND ".join(clauses), args


@router.get("/summary")
async def summary(
    since: str = Query(default="24h"),
    internal: bool = False,
    exclude_platform: bool = True,
    env: str | None = None,
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    where, args = _window(since, internal, env, exclude_platform)
    state_rows = await ctx.db.fetch(
        f"SELECT COALESCE(state, 'UNKNOWN') AS state, count(*) AS n FROM query_events WHERE {where} GROUP BY 1",
        *args,
    )
    source_rows = await ctx.db.fetch(
        f"SELECT COALESCE(source, '') AS source, count(*) AS n FROM query_events WHERE {where} "
        "GROUP BY 1 ORDER BY n DESC, source LIMIT %s",
        *args,
        TOP_N,
    )
    user_rows = await ctx.db.fetch(
        f"SELECT COALESCE(user_name, '') AS user, count(*) AS n FROM query_events WHERE {where} "
        "GROUP BY 1 ORDER BY n DESC, user LIMIT %s",
        *args,
        TOP_N,
    )
    slowest = await ctx.db.fetch(
        "SELECT query_id, user_name, source, state, wall_s, end_time, "
        f"left(sql, {SAMPLE_SQL_CHARS}) AS sql FROM query_events WHERE {where} AND wall_s IS NOT NULL "
        "ORDER BY wall_s DESC NULLS LAST, query_id LIMIT %s",
        *args,
        TOP_N,
    )
    errors = await _top_errors(ctx, where, args, TOP_N)
    return {
        "since": since,
        "exclude_platform": exclude_platform,
        "counts_by_state": {str(r["state"]): int(r["n"]) for r in state_rows},
        "by_source": [{"source": r["source"], "count": int(r["n"])} for r in source_rows],
        "by_user": [{"user": r["user"], "count": int(r["n"])} for r in user_rows],
        "top_slowest": slowest,
        "top_errors": errors,
    }


async def _top_errors(ctx: Ctx, where: str, args: list[Any], limit: int) -> list[dict[str, Any]]:
    rows = await ctx.db.fetch(
        "SELECT COALESCE(error_code, '') AS error_code, COALESCE(error_type, '') AS error_type, count(*) AS n, "
        f"(array_agg(query_id ORDER BY {TS} DESC NULLS LAST))[1] AS sample_query_id, "
        "(array_agg(left(failure_message, " + str(SAMPLE_MESSAGE_CHARS) + ") "
        f"ORDER BY {TS} DESC NULLS LAST))[1] AS sample_message "
        f"FROM query_events WHERE {where} AND state = 'FAILED' "
        "GROUP BY 1, 2 ORDER BY n DESC, error_code, error_type LIMIT %s",
        *args,
        limit,
    )
    return [
        {
            "error_code": r["error_code"],
            "error_type": r["error_type"],
            "count": int(r["n"]),
            "sample_query_id": r["sample_query_id"],
            "sample_message": r["sample_message"],
        }
        for r in rows
    ]


@router.get("/errors/top")
async def errors_top(
    since: str = Query(default="24h"),
    internal: bool = False,
    exclude_platform: bool = True,
    env: str | None = None,
    limit: int = Query(default=TOP_N, ge=1, le=MAX_ERRORS),
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    where, args = _window(since, internal, env, exclude_platform)
    return {"items": await _top_errors(ctx, where, args, limit)}


@router.get("/similar/{query_id}")
async def similar(
    query_id: str,
    internal: bool = False,
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> list[dict[str, Any]]:
    """Earlier runs that share this query's fingerprint (literals are already normalized by core sqlnorm)."""
    own = await ctx.db.fetchrow(f"SELECT fingerprint, {TS} AS ts FROM query_events WHERE query_id = %s", query_id)
    if own is None:
        raise HTTPException(404, "query not found")
    if not own["fingerprint"]:
        return []
    clauses = ["fingerprint = %s", "query_id <> %s", f"{TS} <= %s"]
    args: list[Any] = [own["fingerprint"], query_id, own["ts"]]
    if not internal:
        clauses.append("NOT internal")
    return await ctx.db.fetch(
        "SELECT query_id, end_time, wall_s, state FROM query_events WHERE "
        + " AND ".join(clauses)
        + f" ORDER BY {TS} DESC NULLS LAST, query_id LIMIT %s",
        *args,
        SIMILAR_LIMIT,
    )
