"""/api/v1/impact_analysis"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, field_validator

from starkey_api.core.context import Ctx
from starkey_api.core.deps import get_ctx, require_admin

from . import service as svc

router = APIRouter()

Kind = Literal["dashboard", "app", "notebook", "job", "service"]
Scope = Literal["team", "org", "external"]


class ConsumerIn(BaseModel):
    name: str
    kind: Kind = "dashboard"
    match_source: str | None = None
    match_user: str | None = None
    match_client_tag: str | None = None
    audience_scope: Scope = "team"
    audience_size: int = 0
    owner: str | None = None
    url: str | None = None

    @field_validator("match_source", "match_user", "match_client_tag")
    @classmethod
    def _regex(cls, v: str | None) -> str | None:
        return svc.validate_regex(v)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name required")
        return v

    @field_validator("audience_size")
    @classmethod
    def _size(cls, v: int) -> int:
        if v < 0:
            raise ValueError("audience_size must be >= 0")
        return v


def _require_matcher(body: ConsumerIn) -> None:
    if not (body.match_source or body.match_user or body.match_client_tag):
        raise HTTPException(422, "at least one of match_source, match_user, match_client_tag is required")


COLS = ["name", "kind", "match_source", "match_user", "match_client_tag", "audience_scope", "audience_size",
        "owner", "url"]


@router.get("/consumers")
@router.get("/consumers/")
async def list_consumers(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    items = await ctx.db.fetch("SELECT * FROM impact_analysis_consumers_v ORDER BY name")
    return {"items": items, "total": len(items)}


@router.post("/consumers", status_code=201)
@router.post("/consumers/", status_code=201, include_in_schema=False)
async def create_consumer(body: ConsumerIn, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    _require_matcher(body)
    if await ctx.db.fetchval("SELECT 1 FROM impact_analysis_consumers WHERE name = %s", body.name):
        raise HTTPException(409, f"consumer {body.name!r} exists")
    vals = [getattr(body, c) for c in COLS]
    return await ctx.db.fetchrow(
        f"INSERT INTO impact_analysis_consumers ({', '.join(COLS)}) VALUES ({', '.join(['%s'] * len(COLS))}) "
        "RETURNING *", *vals)


@router.get("/consumers/{cid}")
async def get_consumer(cid: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    row = await ctx.db.fetchrow("SELECT * FROM impact_analysis_consumers_v WHERE id = %s", cid)
    if row is None:
        raise HTTPException(404, "consumer not found")
    return row


@router.put("/consumers/{cid}")
async def update_consumer(cid: int, body: ConsumerIn, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    _require_matcher(body)
    clash = await ctx.db.fetchval(
        "SELECT 1 FROM impact_analysis_consumers WHERE name = %s AND id <> %s", body.name, cid)
    if clash:
        raise HTTPException(409, f"consumer {body.name!r} exists")
    sets = ", ".join(f"{c} = %s" for c in COLS)
    row = await ctx.db.fetchrow(
        f"UPDATE impact_analysis_consumers SET {sets}, updated_at = now() WHERE id = %s RETURNING *",
        *[getattr(body, c) for c in COLS], cid)
    if row is None:
        raise HTTPException(404, "consumer not found")
    return row


@router.delete("/consumers/{cid}", dependencies=[Depends(require_admin)])
async def delete_consumer(cid: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    n = await ctx.db.execute("DELETE FROM impact_analysis_consumers WHERE id = %s", cid)
    if not n:
        raise HTTPException(404, "consumer not found")
    return {"deleted": n}


def _impact_errors(e: Exception) -> HTTPException:
    if isinstance(e, svc.UnknownNode):
        return HTTPException(404, f"unknown lineage node {e}")
    if isinstance(e, svc.DependencyMissing):
        return HTTPException(503, str(e))
    return HTTPException(400, str(e))


@router.post("/report/{fqn:path}")
async def report(fqn: str, depth: int = Query(5, ge=1), ctx: Ctx = Depends(get_ctx)) -> PlainTextResponse:
    try:
        md = await svc.ImpactService(ctx).report(fqn, depth)
    except (svc.UnknownNode, svc.DependencyMissing, ValueError) as e:
        raise _impact_errors(e) from e
    return PlainTextResponse(md, media_type="text/markdown")


@router.get("/{fqn:path}")
async def impact(fqn: str, depth: int = Query(5, ge=1), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        return await svc.ImpactService(ctx).impact(fqn, depth)
    except (svc.UnknownNode, svc.DependencyMissing, ValueError) as e:
        raise _impact_errors(e) from e
