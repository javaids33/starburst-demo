import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin

from . import delivery
from .routing import SEVERITIES, NotifyError
from .service import NotifyService, channel_out

router = APIRouter(tags=["notify"])
admin = [Depends(require_admin)]


def svc_of(ctx: Ctx = Depends(get_ctx)) -> NotifyService:
    return NotifyService(ctx)


def _http(e: NotifyError) -> HTTPException:
    return HTTPException(e.status, str(e))


class ChannelBody(BaseModel):
    name: str
    type: Literal["webhook", "slack", "email", "inapp"]
    team: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class ChannelPatch(BaseModel):
    name: str | None = None
    type: Literal["webhook", "slack", "email", "inapp"] | None = None
    team: str | None = None
    config: dict[str, Any] | None = None
    enabled: bool | None = None


class RouteBody(BaseModel):
    priority: int = 100
    match: dict[str, Any] = Field(default_factory=dict)
    target: Literal["owner", "oncall", "support_channel", "team", "channel", "escalation"]
    channel_id: int | None = None
    throttle_minutes: int = 30
    enabled: bool = True


class RoutePatch(BaseModel):
    priority: int | None = None
    match: dict[str, Any] | None = None
    target: Literal["owner", "oncall", "support_channel", "team", "channel", "escalation"] | None = None
    channel_id: int | None = None
    throttle_minutes: int | None = None
    enabled: bool | None = None


class SimulateBody(BaseModel):
    fqn: str | None = None
    kind: str
    severity: Literal["info", "warning", "critical"] = "warning"
    team: str | None = None


@router.get("")
@router.get("/")
async def summary(svc: NotifyService = Depends(svc_of), user: str = Depends(current_user)) -> dict[str, Any]:
    rows = await svc.db.fetch("SELECT status, count(*) AS n FROM notify_outbox GROUP BY status")
    return {
        "channels": len(await svc.list_channels()),
        "routes": len(await svc.list_routes()),
        "outbox": {r["status"]: int(r["n"]) for r in rows},
        "unread": await svc.inbox_count(str(user)),
    }


# ------------------------------------------------------------------ channels
@router.get("/channels")
async def list_channels(team: str | None = None, svc: NotifyService = Depends(svc_of)) -> dict[str, Any]:
    items = [channel_out(c) for c in await svc.list_channels(team)]
    return {"items": items, "total": len(items)}


@router.post("/channels", status_code=201, dependencies=admin)
async def create_channel(body: ChannelBody, svc: NotifyService = Depends(svc_of)) -> dict[str, Any]:
    try:
        return channel_out(await svc.create_channel(body.name, body.type, body.config, body.team, body.enabled))
    except NotifyError as e:
        raise _http(e) from e


@router.get("/channels/{channel_id}")
async def get_channel(channel_id: int, svc: NotifyService = Depends(svc_of)) -> dict[str, Any]:
    try:
        return channel_out(await svc.get_channel(channel_id))
    except NotifyError as e:
        raise _http(e) from e


@router.put("/channels/{channel_id}", dependencies=admin)
@router.patch("/channels/{channel_id}", dependencies=admin)
async def update_channel(channel_id: int, body: ChannelPatch, svc: NotifyService = Depends(svc_of)) -> dict[str, Any]:
    try:
        return channel_out(await svc.update_channel(channel_id, body.model_dump(exclude_unset=True)))
    except NotifyError as e:
        raise _http(e) from e


@router.delete("/channels/{channel_id}", status_code=204, dependencies=admin)
async def delete_channel(channel_id: int, svc: NotifyService = Depends(svc_of)) -> None:
    try:
        await svc.delete_channel(channel_id)
    except NotifyError as e:
        raise _http(e) from e


@router.post("/channels/{channel_id}/test", dependencies=admin)
async def test_channel(
    channel_id: int, svc: NotifyService = Depends(svc_of), user: str = Depends(current_user)
) -> dict[str, Any]:
    """Deliver a test message synchronously (bypasses the outbox and dedupe)."""
    try:
        ch = await svc.get_channel(channel_id)
    except NotifyError as e:
        raise _http(e) from e
    from .worker import deliver_row

    row = {
        "id": 0,
        "channel_id": ch["id"],
        "recipient": str(user) if ch["type"] == "inapp" and not ch["team"] else None,
        "payload": {
            "kind": "test",
            "title": f"Trino Console test notification for {ch['name']}",
            "body": f"Sent by {user}.",
            "severity": "info",
            "fqn": None,
            "link": None,
        },
    }
    try:
        await asyncio.wait_for(deliver_row(svc, row), 15)
    except Exception as e:  # noqa: BLE001 - report any delivery failure to the caller
        return {"ok": False, "error": delivery.clean_error(e)}
    return {"ok": True, "error": None}


# ------------------------------------------------------------------ routes
@router.get("/routes")
async def list_routes(svc: NotifyService = Depends(svc_of)) -> dict[str, Any]:
    items = await svc.list_routes()
    return {"items": items, "total": len(items)}


@router.post("/routes", status_code=201, dependencies=admin)
async def create_route(body: RouteBody, svc: NotifyService = Depends(svc_of)) -> dict[str, Any]:
    try:
        return await svc.create_route(
            body.match, body.target, body.channel_id, body.priority, body.throttle_minutes, body.enabled
        )
    except NotifyError as e:
        raise _http(e) from e


@router.get("/routes/{route_id}")
async def get_route(route_id: int, svc: NotifyService = Depends(svc_of)) -> dict[str, Any]:
    try:
        return await svc.get_route(route_id)
    except NotifyError as e:
        raise _http(e) from e


@router.put("/routes/{route_id}", dependencies=admin)
@router.patch("/routes/{route_id}", dependencies=admin)
async def update_route(route_id: int, body: RoutePatch, svc: NotifyService = Depends(svc_of)) -> dict[str, Any]:
    try:
        return await svc.update_route(route_id, body.model_dump(exclude_unset=True))
    except NotifyError as e:
        raise _http(e) from e


@router.delete("/routes/{route_id}", status_code=204, dependencies=admin)
async def delete_route(route_id: int, svc: NotifyService = Depends(svc_of)) -> None:
    try:
        await svc.delete_route(route_id)
    except NotifyError as e:
        raise _http(e) from e


@router.post("/simulate")
async def simulate(body: SimulateBody, svc: NotifyService = Depends(svc_of)) -> dict[str, Any]:
    return await svc.resolve(body.fqn, body.kind, body.severity, team=body.team)


# ------------------------------------------------------------------ outbox / inbox
@router.get("/outbox")
async def outbox(
    status: Literal["pending", "sent", "failed", "dead", "suppressed"] | None = None,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    svc: NotifyService = Depends(svc_of),
) -> dict[str, Any]:
    return await svc.list_outbox(status, limit, offset)


@router.get("/inbox")
async def inbox(
    unread: bool = False,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    svc: NotifyService = Depends(svc_of),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    return await svc.list_inbox(str(user), unread, limit, offset)


@router.get("/inbox/count")
async def inbox_count(svc: NotifyService = Depends(svc_of), user: str = Depends(current_user)) -> dict[str, int]:
    return {"unread": await svc.inbox_count(str(user))}


@router.post("/inbox/{inbox_id}/read")
async def mark_read(
    inbox_id: int, svc: NotifyService = Depends(svc_of), user: str = Depends(current_user)
) -> dict[str, Any]:
    if not await svc.mark_read(str(user), inbox_id):
        raise HTTPException(404, "no unread inbox item with that id for you")
    return {"ok": True}


__all__ = ["router", "SEVERITIES"]
