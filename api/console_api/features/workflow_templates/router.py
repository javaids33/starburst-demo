"""/api/v1/workflow_templates

Reads are open to any user; template writes need admin. Preview and instantiate are open to any user.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Response

from ...core.context import Ctx
from ...core.deps import current_user, get_ctx, require_admin
from ...core.trino import TrinoQueryError
from . import service
from . import templates as T

router = APIRouter()


def _tpl_error(e: Exception) -> HTTPException:
    if isinstance(e, T.TemplateError):
        return HTTPException(422, str(e))
    if isinstance(e, service.Conflict):
        return HTTPException(409, str(e))
    if isinstance(e, service.NotFound):
        return HTTPException(404, f"template not found: {e.args[0] if e.args else ''}")
    if isinstance(e, PermissionError):
        return HTTPException(403, str(e))
    raise e


async def _get_or_404(ctx: Ctx, tid: str) -> dict[str, Any]:
    tpl = await service.get_template(ctx.db, tid)
    if tpl is None:
        raise HTTPException(404, f"template not found: {tid}")
    return tpl


async def _resolve(ctx: Ctx, tpl: dict[str, Any], params: Any, user: str | None) -> dict[str, Any]:
    if ctx.trino is None and any(p["type"] == "table" for p in tpl["parameters"]):
        raise HTTPException(503, "trino is unavailable; table parameters cannot be checked")
    try:
        return await service.resolve(ctx, tpl, params, user)
    except TrinoQueryError as e:
        raise HTTPException(422, f"table check failed: {e}") from e


def _params_of(body: dict[str, Any]) -> Any:
    params = body.get("params", {})
    if params is not None and not isinstance(params, dict):
        raise HTTPException(422, "params must be an object")
    return params


@router.get("/templates")
@router.get("/templates/")
async def list_templates(
    q: str | None = None, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    items = await service.list_templates(ctx.db, q)
    return {"items": items, "total": len(items)}


@router.post("/templates", status_code=201, dependencies=[Depends(require_admin)])
@router.post("/templates/", status_code=201, dependencies=[Depends(require_admin)])
async def create_template(
    body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    try:
        return await service.create_template(ctx.db, body, str(user))
    except (T.TemplateError, service.Conflict) as e:
        raise _tpl_error(e) from e


@router.get("/templates/{tid}")
async def get_template(tid: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    return await _get_or_404(ctx, tid)


@router.put("/templates/{tid}", dependencies=[Depends(require_admin)])
async def update_template(
    tid: str, body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    await _get_or_404(ctx, tid)
    try:
        return await service.update_template(ctx.db, tid, body)
    except (T.TemplateError, service.NotFound) as e:
        raise _tpl_error(e) from e


@router.delete("/templates/{tid}", status_code=204, dependencies=[Depends(require_admin)])
async def delete_template(tid: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> Response:
    if not await service.delete_template(ctx.db, tid):
        raise HTTPException(404, f"template not found: {tid}")
    return Response(status_code=204)


@router.post("/templates/{tid}/preview")
async def preview_template(
    tid: str,
    body: dict[str, Any] = Body(default_factory=dict),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    tpl = await _get_or_404(ctx, tid)
    try:
        values = await _resolve(ctx, tpl, _params_of(body), str(user))
        statements = service.preview(tpl, values)
    except T.TemplateError as e:
        raise _tpl_error(e) from e
    return {
        "template_id": tid,
        "params": values,
        "statements": [{"kind": "sql", "sql": s} for s in statements],
        "sql": ";\n\n".join(statements) + ";",
    }


@router.post("/templates/{tid}/instantiate", status_code=201)
async def instantiate_template(
    tid: str, body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    tpl = await _get_or_404(ctx, tid)
    try:
        values = await _resolve(ctx, tpl, _params_of(body), str(user))
        return await service.instantiate(ctx, tpl, values, body.get("name"), body.get("team"), str(user))
    except (T.TemplateError, service.Conflict, PermissionError) as e:
        raise _tpl_error(e) from e
    except RuntimeError as e:
        raise HTTPException(503, str(e)) from e
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
