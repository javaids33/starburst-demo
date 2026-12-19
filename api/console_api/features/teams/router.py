"""HTTP API for teams: /api/v1/teams/... (writes require admin; list endpoints return {items, total})."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx, require_admin
from console_api.core.timeparse import parse_since

from .service import TeamsError, TeamsService

router = APIRouter(tags=["teams"])

RoleT = Literal["viewer", "editor", "admin"]
MatchT = Literal["user", "user_regex", "group", "client_tag", "client_info_group", "source_prefix", "catalog"]


class TeamIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    cost_center: str | None = Field(default=None, max_length=120)
    monthly_budget_usd: float | None = Field(default=None, ge=0)
    oncall: str | None = Field(default=None, max_length=200)


class TeamPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    cost_center: str | None = Field(default=None, max_length=120)
    monthly_budget_usd: float | None = Field(default=None, ge=0)
    oncall: str | None = Field(default=None, max_length=200)


class MemberIn(BaseModel):
    team: str = Field(min_length=1)
    user_name: str = Field(min_length=1, max_length=200)
    role: RoleT = "viewer"


class MappingIn(BaseModel):
    team: str = Field(min_length=1)
    match_type: MatchT
    pattern: str = Field(min_length=1, max_length=500)
    priority: int = 100


class MappingPatch(BaseModel):
    team: str | None = None
    match_type: MatchT | None = None
    pattern: str | None = Field(default=None, min_length=1, max_length=500)
    priority: int | None = None


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except TeamsError as e:
        raise HTTPException(e.status, str(e)) from e


def _service(ctx: Ctx) -> TeamsService:
    return TeamsService(ctx)


def _page(items: list[Any]) -> dict[str, Any]:
    return {"items": items, "total": len(items)}


# ---------------------------------------------------------------- resolve / discovery (literal paths first)


@router.get("/resolve")
async def resolve(
    user: str = Query(..., min_length=1),
    groups: str | None = None,
    tags: str | None = None,
    source: str | None = None,
    catalog: str | None = None,
    client_info: str | None = None,
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    def split(v: str | None) -> list[str]:
        return [x.strip() for x in (v or "").split(",") if x.strip()]

    team = await _service(ctx).resolve_team(
        user, split(groups), split(tags), source or None, catalog or None, client_info or None
    )
    return {"user": user, "team": team}


@router.get("/unmapped-users")
async def unmapped_users(
    since: str = Query("30d", description="1h, 7d, 30d or an ISO-8601 timestamp"),
    limit: int = Query(200, ge=1, le=1000),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        parse_since(since)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    items = await _service(ctx).unmapped_users(since, limit)
    return _page(items)


# ---------------------------------------------------------------- teams


@router.get("")
async def list_teams(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return _page(await _service(ctx).list_teams())


@router.post("", status_code=201, dependencies=[Depends(require_admin)])
async def create_team(body: TeamIn, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    with _errors():
        return await _service(ctx).create_team(body.name, body.cost_center, body.monthly_budget_usd, body.oncall)


@router.get("/{team_id:int}")
async def get_team(team_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    with _errors():
        return await _service(ctx).get_team(team_id)


async def _patch_team(team_id: int, body: TeamPatch, ctx: Ctx) -> dict[str, Any]:
    fields = {k: getattr(body, k) for k in body.model_fields_set}
    with _errors():
        return await _service(ctx).update_team(team_id, fields)


@router.put("/{team_id:int}", dependencies=[Depends(require_admin)])
async def put_team(team_id: int, body: TeamPatch, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await _patch_team(team_id, body, ctx)


@router.patch("/{team_id:int}", dependencies=[Depends(require_admin)])
async def patch_team(team_id: int, body: TeamPatch, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await _patch_team(team_id, body, ctx)


@router.delete("/{team_id:int}", dependencies=[Depends(require_admin)])
async def delete_team(team_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    with _errors():
        return await _service(ctx).delete_team(team_id)


# ---------------------------------------------------------------- members


@router.get("/members")
async def list_members(team: str | None = None, user: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return _page(await _service(ctx).list_members(team=team, user=user))


@router.post("/members", dependencies=[Depends(require_admin)])
async def upsert_member(body: MemberIn, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    with _errors():
        return await _service(ctx).upsert_member(body.team, body.user_name, body.role)


@router.delete("/members", dependencies=[Depends(require_admin)])
async def delete_member(team: str = Query(...), user: str = Query(...), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    with _errors():
        n = await _service(ctx).delete_member(team, user)
    if not n:
        raise HTTPException(404, f"{user!r} is not a member of {team!r}")
    return {"deleted": n}


# ---------------------------------------------------------------- mappings


@router.get("/mappings")
async def list_mappings(team: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return _page(await _service(ctx).list_mappings(team=team))


@router.post("/mappings", status_code=201, dependencies=[Depends(require_admin)])
async def create_mapping(body: MappingIn, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    with _errors():
        return await _service(ctx).create_mapping(body.team, body.match_type, body.pattern, body.priority)


@router.put("/mappings/{mapping_id:int}", dependencies=[Depends(require_admin)])
async def update_mapping(mapping_id: int, body: MappingPatch, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    fields = {k: getattr(body, k) for k in body.model_fields_set if getattr(body, k) is not None}
    with _errors():
        return await _service(ctx).update_mapping(mapping_id, fields)


@router.delete("/mappings/{mapping_id:int}", dependencies=[Depends(require_admin)])
async def delete_mapping(mapping_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    with _errors():
        await _service(ctx).delete_mapping(mapping_id)
    return {"deleted": mapping_id}
