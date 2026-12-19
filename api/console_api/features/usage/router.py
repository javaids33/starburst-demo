"""/api/v1/usage"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin

from .ingest import canon, logical, merge_versions, mv_names

router = APIRouter()

_BY = {"queries": "queries", "users": "distinct_users", "bytes": "bytes_read"}


def _since_day(since: str | None, default_days: int = 30) -> date:
    if not since:
        return date.today() - timedelta(days=default_days)
    from console_api.core.timeparse import parse_since

    try:
        return parse_since(since).date()
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


def _norm_fqn(f: str) -> str:
    n = canon(f)
    if not n:
        raise HTTPException(422, f"invalid table fqn: {f!r}")
    return n


def _jsonable(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        out.append({k: (v.isoformat() if isinstance(v, date) else v) for k, v in r.items()})
    return out


def _page(rows: list[dict[str, Any]]) -> dict[str, Any]:
    items = _jsonable(rows)
    return {"items": items, "total": len(items)}


@router.get("/tables/top")
@router.get("/tables/top/")
async def tables_top(
    since: str | None = None,
    by: str = Query("queries", pattern="^(queries|users|bytes)$"),
    catalog: str | None = None,
    limit: int = Query(20, ge=1, le=500),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    order = _BY[by]
    await merge_versions(ctx)
    rows = await ctx.db.fetch(
        "SELECT fqn, sum(queries)::bigint AS queries, count(DISTINCT user_name)::bigint AS distinct_users, "
        "sum(bytes_read)::bigint AS bytes_read, sum(rows_read)::bigint AS rows_read, sum(failed)::bigint AS failed, "
        "max(day) AS last_used, (sum(queries) + 3 * count(DISTINCT user_name))::bigint AS score "
        "FROM usage_table_daily WHERE day >= %s AND (%s::text IS NULL OR split_part(fqn, '.', 1) = %s) "
        f"GROUP BY fqn ORDER BY {order} DESC, fqn LIMIT %s",
        _since_day(since),
        catalog.lower() if catalog else None,
        catalog.lower() if catalog else None,
        limit,
    )
    return _page(rows)


@router.get("/tables/{fqn:path}/usage")
async def table_usage(fqn: str, days: int = Query(90, ge=1, le=400), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    f = _norm_fqn(fqn)
    f = logical(f, await mv_names(ctx.db))
    await merge_versions(ctx)
    start = date.today() - timedelta(days=days)
    series = await ctx.db.fetch(
        "SELECT day, sum(queries)::bigint AS queries, count(DISTINCT user_name)::bigint AS users, "
        "sum(bytes_read)::bigint AS bytes_read, sum(failed)::bigint AS failed "
        "FROM usage_table_daily WHERE fqn = %s AND day >= %s GROUP BY day ORDER BY day",
        f,
        start,
    )
    users = await ctx.db.fetch(
        "SELECT user_name, sum(queries)::bigint AS queries, max(day) AS last_used FROM usage_table_daily "
        "WHERE fqn = %s AND day >= %s GROUP BY user_name ORDER BY queries DESC, user_name LIMIT 20",
        f,
        start,
    )
    workload: list[dict[str, Any]] = []
    try:
        workload = await ctx.db.fetch(
            "SELECT coalesce(w.workload_type, 'unclassified') AS workload_type, count(*)::bigint AS queries "
            "FROM query_events_completed e JOIN workload_classifier_v w ON w.query_id = e.query_id "
            "WHERE NOT e.internal AND e.end_time >= %s "
            "AND COALESCE(NULLIF(e.input_tables, '{}'), e.tables) @> ARRAY[%s] "
            "GROUP BY 1 ORDER BY 2 DESC",
            start,
            f,
        )
    except Exception:  # workload_classifier not installed
        workload = []
    return {
        "fqn": f,
        "days": days,
        "series": _jsonable(series),
        "top_users": _jsonable(users),
        "workload_types": workload,
        "totals": {
            "queries": sum(int(r["queries"]) for r in series),
            "users": len(users),
            "bytes_read": sum(int(r["bytes_read"] or 0) for r in series),
        },
    }


@router.get("/columns")
@router.get("/columns/")
async def columns(table: str, days: int = Query(30, ge=1, le=400), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    rows = await ctx.db.fetch(
        "SELECT column_name, sum(queries)::bigint AS queries, count(DISTINCT user_name)::bigint AS users, "
        "max(day) AS last_used FROM usage_column_daily WHERE fqn = %s AND day >= %s "
        "GROUP BY column_name ORDER BY queries DESC, column_name",
        _norm_fqn(table),
        date.today() - timedelta(days=days),
    )
    return _page(rows)


@router.get("/trending")
@router.get("/trending/")
async def trending(
    window: int = Query(7, ge=1, le=90), limit: int = Query(20, ge=1, le=200), ctx: Ctx = Depends(get_ctx)
) -> dict[str, Any]:
    await merge_versions(ctx)
    today = date.today()
    cur_start = today - timedelta(days=window - 1)
    prev_start = cur_start - timedelta(days=window)
    rows = await ctx.db.fetch(
        "SELECT fqn, "
        "sum(queries) FILTER (WHERE day >= %s)::bigint AS current, "
        "sum(queries) FILTER (WHERE day < %s)::bigint AS previous "
        "FROM usage_table_daily WHERE day >= %s GROUP BY fqn",
        cur_start,
        cur_start,
        prev_start,
    )
    items: list[dict[str, Any]] = []
    for r in rows:
        cur, prev = int(r["current"] or 0), int(r["previous"] or 0)
        if cur <= 0:
            continue
        pct = round((cur - prev) / max(prev, 1) * 100, 1)
        items.append({"fqn": r["fqn"], "current": cur, "previous": prev, "trend_pct": pct})
    items.sort(key=lambda i: (-i["trend_pct"], -i["current"], i["fqn"]))
    items = items[:limit]
    if items:
        daily = await ctx.db.fetch(
            "SELECT fqn, day, sum(queries)::bigint AS queries FROM usage_table_daily "
            "WHERE fqn = ANY(%s) AND day >= %s GROUP BY fqn, day",
            [i["fqn"] for i in items],
            prev_start,
        )
        by: dict[str, dict[date, int]] = {}
        for d in daily:
            by.setdefault(d["fqn"], {})[d["day"]] = int(d["queries"])
        span = [prev_start + timedelta(days=k) for k in range(window * 2)]
        for i in items:
            i["spark"] = [by.get(i["fqn"], {}).get(d, 0) for d in span]
    return {"items": items, "total": len(items), "window": window}


@router.get("/unused")
@router.get("/unused/")
async def unused(
    days: int = Query(30, ge=1, le=400), limit: int = Query(200, ge=1, le=2000), ctx: Ctx = Depends(get_ctx)
) -> dict[str, Any]:
    """Known tables (seen in usage history, product members, or written by queries) with no reads in `days`."""
    await merge_versions(ctx)
    cutoff = date.today() - timedelta(days=days)
    mvs = sorted(await mv_names(ctx.db))
    rows = await ctx.db.fetch(
        "WITH known AS ("
        " SELECT fqn FROM usage_table_daily"
        " UNION SELECT fqn FROM usage_product_members"
        " UNION SELECT CASE WHEN regexp_replace(output_table, '__v[0-9]+$', '') = ANY(%s)"
        "   THEN regexp_replace(output_table, '__v[0-9]+$', '') ELSE output_table END"
        "   FROM query_events WHERE output_table IS NOT NULL AND NOT internal"
        "   AND end_time >= now() - interval '400 days'"
        "), last AS (SELECT fqn, max(day) AS last_used FROM usage_table_daily GROUP BY fqn) "
        "SELECT k.fqn, l.last_used FROM known k LEFT JOIN last l ON l.fqn = k.fqn "
        "WHERE split_part(k.fqn, '.', 1) NOT IN ('system', 'jmx') "
        "AND split_part(k.fqn, '.', 2) <> 'information_schema' "
        "AND (l.last_used IS NULL OR l.last_used < %s) ORDER BY l.last_used NULLS FIRST, k.fqn LIMIT %s",
        mvs,
        cutoff,
        limit,
    )
    today = date.today()
    for r in rows:
        r["days_unused"] = (today - r["last_used"]).days if r["last_used"] else None
    return _page(rows)


@router.get("/popularity")
@router.get("/popularity/")
async def popularity(fqns: str = "", ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    wanted = [f for f in (canon(x.strip()) for x in fqns.split(",")) if f]
    if not wanted:
        return {"items": [], "total": 0}
    rows = await ctx.db.fetch(
        "SELECT fqn, reads_30d, users_30d FROM usage_popularity WHERE fqn = ANY(%s)", wanted
    )
    have = {r["fqn"]: r for r in rows}
    items = [have.get(f) or {"fqn": f, "reads_30d": 0, "users_30d": 0} for f in dict.fromkeys(wanted)]
    return {"items": items, "total": len(items)}


# ---------------------------------------------------------------- data products


class ProductIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    owner: str | None = None
    tag: str | None = None
    members: list[str] = Field(default_factory=list)


def _members(raw: list[str]) -> list[str]:
    return list(dict.fromkeys(_norm_fqn(m) for m in raw))


async def _product(ctx: Ctx, pid: int) -> dict[str, Any]:
    p = await ctx.db.fetchrow(
        "SELECT id, name, description, owner, tag, created_at FROM usage_products WHERE id = %s", pid
    )
    if not p:
        raise HTTPException(404, "product not found")
    mem = await ctx.db.fetch("SELECT fqn FROM usage_product_members WHERE product_id = %s ORDER BY fqn", pid)
    p["members"] = [m["fqn"] for m in mem]
    p["created_at"] = p["created_at"].isoformat() if p.get("created_at") else None
    return p


async def _set_members(tx: Any, pid: int, members: list[str]) -> None:
    await tx.execute("DELETE FROM usage_product_members WHERE product_id = %s", pid)
    for m in members:
        await tx.execute(
            "INSERT INTO usage_product_members (product_id, fqn) VALUES (%s, %s) ON CONFLICT DO NOTHING", pid, m
        )


@router.get("/products")
@router.get("/products/")
async def list_products(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    rows = await ctx.db.fetch(
        "SELECT p.id, p.name, p.description, p.owner, p.tag, count(m.fqn)::int AS member_count "
        "FROM usage_products p LEFT JOIN usage_product_members m ON m.product_id = p.id "
        "GROUP BY p.id ORDER BY p.name"
    )
    return _page(rows)


@router.post("/products", status_code=201)
@router.post("/products/", status_code=201, include_in_schema=False)
async def create_product(
    body: ProductIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    members = _members(body.members)
    if await ctx.db.fetchval("SELECT 1 FROM usage_products WHERE name = %s", body.name):
        raise HTTPException(409, "a product with that name exists")
    async with ctx.db.transaction() as tx:
        pid = await tx.fetchval(
            "INSERT INTO usage_products (name, description, owner, tag) VALUES (%s, %s, %s, %s) RETURNING id",
            body.name,
            body.description,
            body.owner or str(user),
            body.tag,
        )
        await _set_members(tx, pid, members)
    return await _product(ctx, pid)


@router.get("/products/{pid}")
async def get_product(pid: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await _product(ctx, pid)


@router.put("/products/{pid}")
async def update_product(pid: int, body: ProductIn, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    await _product(ctx, pid)
    members = _members(body.members)
    clash = await ctx.db.fetchval("SELECT 1 FROM usage_products WHERE name = %s AND id <> %s", body.name, pid)
    if clash:
        raise HTTPException(409, "a product with that name exists")
    async with ctx.db.transaction() as tx:
        await tx.execute(
            "UPDATE usage_products SET name = %s, description = %s, owner = %s, tag = %s WHERE id = %s",
            body.name,
            body.description,
            body.owner,
            body.tag,
            pid,
        )
        await _set_members(tx, pid, members)
    return await _product(ctx, pid)


@router.delete("/products/{pid}", dependencies=[Depends(require_admin)])
async def delete_product(pid: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    n = await ctx.db.execute("DELETE FROM usage_products WHERE id = %s", pid)
    if not n:
        raise HTTPException(404, "product not found")
    return {"deleted": pid}


@router.get("/products/{pid}/usage")
async def product_usage(pid: int, days: int = Query(30, ge=1, le=400), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    """Usage of a product: queries and users are deduplicated across member tables (distinct query_id / user)."""
    p = await _product(ctx, pid)
    members = p["members"]
    start = date.today() - timedelta(days=days)
    if not members:
        return {"product": p, "days": days, "queries": 0, "users": 0, "series": [], "members": []}
    where = (
        "NOT internal AND end_time >= %s AND NOT ('feature:quality_checks' = ANY(client_tags)) "
        "AND COALESCE(NULLIF(input_tables, '{}'), tables) && %s"
    )
    tot = await ctx.db.fetchrow(
        "SELECT count(*)::bigint AS queries, count(DISTINCT user_name)::bigint AS users "
        f"FROM query_events_completed WHERE {where}",
        start,
        members,
    )
    series = await ctx.db.fetch(
        "SELECT (end_time AT TIME ZONE 'UTC')::date AS day, count(*)::bigint AS queries, "
        f"count(DISTINCT user_name)::bigint AS users FROM query_events_completed WHERE {where} GROUP BY 1 ORDER BY 1",
        start,
        members,
    )
    per = await ctx.db.fetch(
        "SELECT fqn, sum(queries)::bigint AS queries, count(DISTINCT user_name)::bigint AS users "
        "FROM usage_table_daily WHERE fqn = ANY(%s) AND day >= %s GROUP BY fqn ORDER BY queries DESC",
        members,
        start,
    )
    seen = {r["fqn"] for r in per}
    per += [{"fqn": m, "queries": 0, "users": 0} for m in members if m not in seen]
    return {
        "product": p,
        "days": days,
        "queries": int((tot or {}).get("queries") or 0),
        "users": int((tot or {}).get("users") or 0),
        "series": _jsonable(series),
        "members": per,
    }
