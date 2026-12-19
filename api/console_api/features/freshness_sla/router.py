"""/api/v1/freshness_sla"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx, require_admin

from .service import FreshnessSlaService, SlaError

router = APIRouter()


def _svc(ctx: Ctx) -> FreshnessSlaService:
    return ctx.registry.service("freshness_sla") or FreshnessSlaService(ctx)


class SlaBody(BaseModel):
    fqn: str
    kind: str
    deadline_time: str | None = None
    tz: str = "UTC"
    max_age_minutes: int | None = None
    grace_minutes: int = 0
    owner: str | None = None
    enabled: bool = True


class SlaPatch(BaseModel):
    kind: str | None = None
    deadline_time: str | None = None
    tz: str | None = None
    max_age_minutes: int | None = None
    grace_minutes: int | None = None
    owner: str | None = None
    enabled: bool | None = None


def _items(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"items": rows, "total": len(rows)}


async def _list_slas(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return _items(await _svc(ctx).list_slas())


async def _create_sla(body: SlaBody, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        return await _svc(ctx).create_sla(body.model_dump())
    except SlaError as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:
        if "unique" in str(e).lower() or "duplicate" in str(e).lower():
            raise HTTPException(409, f"an SLA for {body.fqn} already exists") from e
        raise


for _p in ("/slas", "/slas/"):
    router.add_api_route(_p, _list_slas, methods=["GET"], include_in_schema=_p == "/slas")
    router.add_api_route(
        _p, _create_sla, methods=["POST"], dependencies=[Depends(require_admin)], include_in_schema=_p == "/slas"
    )


@router.get("/slas/{sla_id}")
async def get_sla(sla_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    sla = await _svc(ctx).get_sla(sla_id)
    if sla is None:
        raise HTTPException(404, "no such SLA")
    return sla


@router.put("/slas/{sla_id}", dependencies=[Depends(require_admin)])
async def update_sla(sla_id: int, body: SlaPatch, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        sla = await _svc(ctx).update_sla(sla_id, body.model_dump(exclude_unset=True))
    except SlaError as e:
        raise HTTPException(422, str(e)) from e
    if sla is None:
        raise HTTPException(404, "no such SLA")
    return sla


@router.delete("/slas/{sla_id}", dependencies=[Depends(require_admin)])
async def delete_sla(sla_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    if not await _svc(ctx).delete_sla(sla_id):
        raise HTTPException(404, "no such SLA")
    return {"deleted": sla_id}


async def _status(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return _items(await _svc(ctx).status())


router.add_api_route("/status", _status, methods=["GET"])
router.add_api_route("/status/", _status, methods=["GET"], include_in_schema=False)


async def _breaches(fqn: str | None = None, open_only: bool = False, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return _items(await _svc(ctx).breaches(fqn, open_only))


router.add_api_route("/breaches", _breaches, methods=["GET"])
router.add_api_route("/breaches/", _breaches, methods=["GET"], include_in_schema=False)


@router.post("/slas/{sla_id}/evaluate", dependencies=[Depends(require_admin)])
async def evaluate_now(sla_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    svc = _svc(ctx)
    sla = await svc.get_sla(sla_id)
    if sla is None:
        raise HTTPException(404, "no such SLA")
    return await svc.evaluate_sla(sla)
