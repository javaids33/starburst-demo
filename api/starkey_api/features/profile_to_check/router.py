"""/api/v1/profile_to_check: schedule a check from a query fingerprint in the caller's personal profile."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ...core.context import Ctx
from ...core.deps import current_user, get_ctx
from . import service

router = APIRouter()


def _map(e: Exception) -> HTTPException:
    if isinstance(e, service.Forbidden):
        return HTTPException(403, str(e))
    if isinstance(e, service.NotFound):
        return HTTPException(404, str(e))
    if isinstance(e, service.Unavailable):
        return HTTPException(503, str(e))
    if isinstance(e, service.Rejected):
        return HTTPException(422, str(e))
    raise e


@router.get("/from-fingerprint")
async def preview(
    fingerprint: str = Query(..., min_length=1, max_length=200),
    ctx: Ctx = Depends(get_ctx),
    caller: str = Depends(current_user),
) -> dict[str, Any]:
    """What the modal shows before the click: owner, target table, SELECT text and suggested cron."""
    try:
        return await service.resolve(ctx, fingerprint, str(caller))
    except (service.Forbidden, service.NotFound, service.Rejected) as e:
        raise _map(e) from e


@router.post("/from-fingerprint", status_code=201)
@router.post("/from-fingerprint/", status_code=201)
async def create_from_fingerprint(
    body: dict[str, Any] = Body(...),
    ctx: Ctx = Depends(get_ctx),
    caller: str = Depends(current_user),
) -> dict[str, Any]:
    """Create a quality check (and its schedule) from a personal query.

    body: {fingerprint, cron?, assertion: {type: non_empty|row_count_between|scalar_threshold, min?, max?},
    notify_channel_id?}. Returns {check_id, schedule_id, ...}.
    """
    cron = body.get("cron")
    if cron is not None and not isinstance(cron, str):
        raise HTTPException(422, "cron must be a string")
    try:
        return await service.create_check(
            ctx,
            fingerprint=str(body.get("fingerprint") or ""),
            caller=str(caller),
            assertion=body.get("assertion"),
            cron=cron,
            notify_channel_id=body.get("notify_channel_id"),
        )
    except (service.Forbidden, service.NotFound, service.Rejected, service.Unavailable) as e:
        raise _map(e) from e
