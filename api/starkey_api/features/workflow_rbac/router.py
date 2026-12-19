"""/api/v1/workflow_rbac

Grants CRUD needs a settings admin. Bootstrap needs the team's admin role (or a settings admin).
Reads and /check-writes are open to any user.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from ...core.context import Ctx
from ...core.deps import current_user, get_ctx, require_admin
from ...core.trino import TrinoQueryError
from .service import RbacError, WorkflowRbacService

router = APIRouter()


def _err(e: RbacError) -> HTTPException:
    return HTTPException(e.status, str(e))


def _grant(g: dict[str, Any]) -> dict[str, Any]:
    out = dict(g)
    if out.get("created_at") is not None:
        out["created_at"] = str(out["created_at"])
    return out


@router.get("/grants")
@router.get("/grants/")
async def list_grants(team: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    rows = await WorkflowRbacService(ctx).list_grants(team)
    items = [_grant(g) for g in rows]
    return {"items": items, "total": len(items)}


@router.post("/grants", dependencies=[Depends(require_admin)])
@router.post("/grants/", dependencies=[Depends(require_admin)], include_in_schema=False)
async def upsert_grant(
    body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    try:
        row = await WorkflowRbacService(ctx).upsert_grant(
            body.get("team"), body.get("catalog"), body.get("schema_name") or body.get("schema"),
            body.get("allow_write", True), by=str(user),
        )
    except RbacError as e:
        raise _err(e) from e
    return _grant(row)


@router.delete("/grants/{team}/{catalog}/{schema_name}", dependencies=[Depends(require_admin)])
async def delete_grant(team: str, catalog: str, schema_name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        await WorkflowRbacService(ctx).delete_grant(team, catalog, schema_name)
    except RbacError as e:
        raise _err(e) from e
    return {"deleted": True}


@router.post("/teams/{team}/bootstrap")
async def bootstrap(
    team: str, body: dict[str, Any] | None = Body(default=None), ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    svc = WorkflowRbacService(ctx)
    if not await svc.can_bootstrap(user, team):
        raise HTTPException(403, f"only a team admin can bootstrap team {team!r}")
    try:
        return await svc.bootstrap(team, str(user), (body or {}).get("catalog") or "iceberg")
    except RbacError as e:
        raise _err(e) from e
    except TrinoQueryError as e:
        raise HTTPException(502, f"could not create the team schema: {e}") from e


@router.post("/check-writes")
@router.post("/check-writes/")
async def check_writes(body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    stmts = body.get("statements")
    if not isinstance(stmts, list):
        raise HTTPException(422, "statements must be a list")
    try:
        violations = await WorkflowRbacService(ctx).check_writes(body.get("team"), stmts)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return {"ok": not violations, "violations": violations}
