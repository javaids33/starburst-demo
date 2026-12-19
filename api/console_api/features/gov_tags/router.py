"""/api/v1/gov_tags"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx

from .contract import CONTACT_FIELDS
from .service import GovTagsService, InvalidFqn, canonical_fqn

router = APIRouter()


def svc(ctx: Ctx = Depends(get_ctx)) -> GovTagsService:
    return GovTagsService(ctx)


def _fqn(raw: str) -> str:
    try:
        return canonical_fqn(raw)
    except InvalidFqn as e:
        raise HTTPException(422, str(e)) from e


class TagBody(BaseModel):
    """PUT body: either {key, value} or {tags: {key: value}}."""

    key: str | None = None
    value: str | None = None
    tags: dict[str, str] | None = None
    source: str = "manual"
    confidence: float | None = None


class ContactsBody(BaseModel):
    owner: str | None = None
    team: str | None = None
    oncall: str | None = None
    support_channel: str | None = None


@router.get("/objects/{fqn:path}/tags")
async def get_tags(fqn: str, s: GovTagsService = Depends(svc)) -> dict[str, Any]:
    items = await s.get_tags(_fqn(fqn))
    return {"items": items, "total": len(items)}


@router.put("/objects/{fqn:path}/tags")
async def put_tags(
    fqn: str, body: TagBody, s: GovTagsService = Depends(svc), user: str = Depends(current_user)
) -> dict[str, Any]:
    f = _fqn(fqn)
    pairs = dict(body.tags or {})
    if body.key is not None:
        pairs[body.key] = body.value or ""
    if not pairs:
        raise HTTPException(422, "provide key/value or tags")
    skipped: list[str] = []
    for k, v in pairs.items():
        try:
            ok = await s.set_tag(f, k, v, body.source, str(user), body.confidence)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        if not ok:
            skipped.append(k)
    items = await s.get_tags(f)
    return {"items": items, "total": len(items), "skipped": skipped}


@router.delete("/objects/{fqn:path}/tags")
async def delete_tag(
    fqn: str, key: str = Query(...), s: GovTagsService = Depends(svc), user: str = Depends(current_user)
) -> dict[str, Any]:
    deleted = await s.delete_tag(_fqn(fqn), key, str(user))
    if not deleted:
        raise HTTPException(404, "tag not found")
    return {"deleted": True}


@router.get("/objects/{fqn:path}/contacts")
async def get_contacts(fqn: str, s: GovTagsService = Depends(svc)) -> dict[str, Any]:
    return await s.get_contacts(_fqn(fqn))


@router.put("/objects/{fqn:path}/contacts")
async def put_contacts(
    fqn: str, body: ContactsBody, s: GovTagsService = Depends(svc), user: str = Depends(current_user)
) -> dict[str, Any]:
    fields = {k: getattr(body, k) for k in body.model_fields_set if k in CONTACT_FIELDS}
    return await s.set_contacts(_fqn(fqn), fields, "manual", str(user))


@router.get("/objects/{fqn:path}/effective")
async def get_effective(fqn: str, s: GovTagsService = Depends(svc)) -> dict[str, Any]:
    f = _fqn(fqn)
    return {"fqn": f, "contacts": await s.effective_contacts(f), "tags": await s.effective_tags(f)}


@router.get("/tags")
async def list_tags(
    key: str | None = None, value: str | None = None, s: GovTagsService = Depends(svc)
) -> dict[str, Any]:
    items = await s.list_tags(key, value)
    return {"items": items, "total": len(items)}


@router.get("/history")
async def history(fqn: str | None = None, s: GovTagsService = Depends(svc)) -> dict[str, Any]:
    items = await s.history(_fqn(fqn) if fqn else None)
    return {"items": items, "total": len(items)}


@router.get("/suggestions")
async def suggestions(
    status: str | None = Query(None, pattern="^(pending|accepted|rejected)$"),
    schema: str | None = Query(None, description="catalog or catalog.schema prefix"),
    field: str | None = None,
    source: str | None = None,
    min_confidence: float | None = Query(None, ge=0, le=1),
    s: GovTagsService = Depends(svc),
) -> dict[str, Any]:
    items = await s.list_suggestions(
        status, schema=_fqn(schema) if schema else None, field=field, source=source, min_confidence=min_confidence
    )
    return {"items": items, "total": len(items)}


class BulkBody(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    verb: str = Field(pattern="^(accept|reject)$")


@router.post("/suggestions/bulk")
async def bulk(body: BulkBody, s: GovTagsService = Depends(svc), user: str = Depends(current_user)) -> dict[str, Any]:
    return await s.bulk_decide(body.ids, body.verb, str(user))


@router.post("/suggestions/derive")
async def derive(
    schema: str = Query(..., description="catalog.schema"),
    s: GovTagsService = Depends(svc),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    try:
        return await s.derive_contact_suggestions(_fqn(schema))
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/suggestions/{sid}/accept")
async def accept(sid: int, s: GovTagsService = Depends(svc), user: str = Depends(current_user)) -> dict[str, Any]:
    res = await s.accept_suggestion(sid, str(user))
    if res is None:
        raise HTTPException(404, "suggestion not found")
    return res


@router.post("/suggestions/{sid}/reject")
async def reject(sid: int, s: GovTagsService = Depends(svc), user: str = Depends(current_user)) -> dict[str, Any]:
    res = await s.reject_suggestion(sid, str(user))
    if res is None:
        raise HTTPException(404, "suggestion not found")
    return res
