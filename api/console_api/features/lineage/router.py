"""/api/v1/lineage"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin
from console_api.core.sqlsafe import split_fqn

from . import graph as g
from . import ingest, views
from .service import LineageService

router = APIRouter()


def _norm(fqn: str) -> str:
    try:
        return ".".join(split_fqn(fqn))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


class ManualEdge(BaseModel):
    src: str
    dst: str


@router.get("")
@router.get("/")
async def list_nodes(
    q: str | None = None, kind: str | None = None,
    limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    where, args = "WHERE true", []
    if q:
        where += " AND id ILIKE %s"
        args.append(f"%{q}%")
    if kind:
        where += " AND kind = %s"
        args.append(kind)
    total = await ctx.db.fetchval(f"SELECT count(*) FROM lineage_nodes {where}", *args)
    items = await ctx.db.fetch(
        f"SELECT id, kind, first_seen, last_seen, last_write_at, last_write_query_id FROM lineage_nodes {where} "
        "ORDER BY id LIMIT %s OFFSET %s", *args, limit, offset,
    )
    return {"items": items, "total": int(total or 0)}


@router.get("/graph")
async def get_graph(
    root: str, direction: Literal["up", "down", "both"] = "both", depth: int = Query(3, ge=1, le=10),
    columns: bool = False, ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    return await g.graph(ctx.db, _norm(root), direction, depth, columns)


@router.get("/node/{fqn:path}")
async def get_node(fqn: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    f = _norm(fqn)
    node = await ctx.db.fetchrow("SELECT * FROM lineage_nodes WHERE id = %s", f)
    if node is None:
        raise HTTPException(404, f"no lineage node {f}")
    svc = LineageService(ctx)
    up = await svc.upstream(f, 1)
    down = await svc.downstream(f, 1)
    err = await ctx.db.fetchrow("SELECT error, ts FROM lineage_view_errors WHERE fqn = %s", f)
    return {**node, "upstream": up, "downstream": down, "view_error": err}


@router.get("/columns")
async def get_columns(fqn: str, depth: int = Query(5, ge=1, le=10), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    parts = split_fqn(fqn)
    svc = LineageService(ctx)
    if len(parts) == 4:
        f = ".".join(parts)
        return {"fqn": f, "upstream": await svc.column_upstream(f, depth),
                "downstream": await svc.column_downstream(f, depth)}
    if len(parts) != 3:
        raise HTTPException(400, "fqn must be catalog.schema.table or catalog.schema.table.column")
    t = ".".join(parts)
    cols = "src_table, src_col, dst_table, dst_col, edge_type, transform, last_seen"
    return {
        "fqn": t,
        "upstream": await ctx.db.fetch(
            f"SELECT {cols} FROM lineage_column_edges WHERE dst_table = %s ORDER BY dst_col, src_table, src_col", t),
        "downstream": await ctx.db.fetch(
            f"SELECT {cols} FROM lineage_column_edges WHERE src_table = %s ORDER BY src_col, dst_table, dst_col", t),
    }


@router.post("/rescan", dependencies=[Depends(require_admin)])
async def rescan(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        stats = await views.rescan(ctx)
    except RuntimeError as e:
        raise HTTPException(503, str(e)) from e
    stats["events"] = await ingest.drain(ctx)
    return stats


@router.post("/edges")
async def add_edge(
    body: ManualEdge, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    src, dst = _norm(body.src), _norm(body.dst)
    if src == dst:
        raise HTTPException(400, "src and dst must differ")
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    async with ctx.db.transaction() as tx:
        await tx.execute(ingest.UPSERT_NODE, src, "table", now, now)
        await tx.execute(ingest.UPSERT_NODE, dst, "table", now, now)
        await tx.execute(ingest.INSERT_RUN, src, dst, "manual", f"manual:{user}")
        await tx.execute(ingest.UPSERT_EDGE, src, dst, "manual", now, now, src, dst, "manual", f"manual:{user}")
    return {"src": src, "dst": dst, "edge_type": "manual"}


@router.delete("/edges", dependencies=[Depends(require_admin)])
async def delete_edge(
    src: str, dst: str, edge_type: Literal["write", "view", "job", "manual"] = "manual",
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    s, d = _norm(src), _norm(dst)
    n = await ctx.db.execute(
        "DELETE FROM lineage_edges WHERE src = %s AND dst = %s AND edge_type = %s", s, d, edge_type
    )
    await ctx.db.execute(
        "DELETE FROM lineage_edge_runs WHERE src = %s AND dst = %s AND edge_type = %s", s, d, edge_type)
    if not n:
        raise HTTPException(404, "edge not found")
    return {"deleted": n}
