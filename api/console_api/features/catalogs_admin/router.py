"""/api/v1/catalogs_admin. Reads are open; every write requires admin."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ...core.context import Ctx
from ...core.deps import get_ctx, require_admin
from .connectors import templates
from .health import catalog_health
from .service import CatalogError, CatalogsAdminService

router = APIRouter()


class CreateBody(BaseModel):
    name: str
    connector: str
    properties: dict[str, Any] = Field(default_factory=dict)
    note: str | None = None


class UpdateBody(BaseModel):
    properties: dict[str, Any] = Field(default_factory=dict)
    note: str | None = None


class AdoptBody(BaseModel):
    connector: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except CatalogError as e:
        detail: Any = str(e) if not e.extra else {"message": str(e), **e.extra}
        raise HTTPException(e.status, detail) from e


def _svc(ctx: Ctx) -> CatalogsAdminService:
    return CatalogsAdminService(ctx)


@router.get("/connectors")
async def connectors() -> dict[str, Any]:
    items = templates()
    return {"items": items, "total": len(items)}


@router.get("/catalogs")
async def list_catalogs(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    with _errors():
        items = await _svc(ctx).list_catalogs()
    return {"items": items, "total": len(items)}


@router.get("/health")
async def health(minutes: int = Query(60, ge=1, le=1440), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    """Per-catalog probe status, p95, failure rate and source pull volume (joined client-side by catalog name)."""
    try:
        rows = await _svc(ctx).list_catalogs()
    except Exception:
        rows = []
    items = await catalog_health(ctx, {r["name"]: r.get("connector") for r in rows}, minutes)
    return {"minutes": minutes, "items": items}


@router.post("/catalogs", status_code=201)
async def create_catalog(body: CreateBody, ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)):
    with _errors():
        return await _svc(ctx).create(body.name, body.connector, body.properties, str(user), body.note)


@router.get("/catalogs/{name}")
async def get_catalog(name: str, ctx: Ctx = Depends(get_ctx)):
    with _errors():
        return await _svc(ctx).get_definition(name)


@router.put("/catalogs/{name}")
async def update_catalog(name: str, body: UpdateBody, ctx: Ctx = Depends(get_ctx),
                         user: str = Depends(require_admin)):
    with _errors():
        return await _svc(ctx).update(name, body.properties, str(user), body.note)


@router.post("/catalogs/{name}/test")
async def test_catalog(name: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)):
    return await _svc(ctx).test(name)


@router.post("/catalogs/{name}/disable")
async def disable_catalog(name: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)):
    with _errors():
        return await _svc(ctx).disable(name, str(user))


@router.post("/catalogs/{name}/enable")
async def enable_catalog(name: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)):
    with _errors():
        return await _svc(ctx).enable(name, str(user))


@router.get("/catalogs/{name}/versions")
async def versions(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    with _errors():
        items = await _svc(ctx).list_versions(name)
    return {"items": items, "total": len(items)}


@router.post("/catalogs/{name}/rollback/{version}")
async def rollback(name: str, version: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)):
    with _errors():
        return await _svc(ctx).rollback(name, version, str(user))


@router.delete("/catalogs/{name}")
async def delete_catalog(name: str, confirm: str | None = None, ctx: Ctx = Depends(get_ctx),
                         user: str = Depends(require_admin)) -> dict[str, Any]:
    with _errors():
        await _svc(ctx).delete(name, confirm, str(user))
    return {"deleted": name}


@router.get("/catalogs/{name}/history")
async def history(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    items = await _svc(ctx).history(name)
    return {"items": items, "total": len(items)}


@router.post("/adopt/{name}")
async def adopt(name: str, body: AdoptBody, ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)):
    with _errors():
        return await _svc(ctx).adopt(name, body.connector or "", body.properties, str(user))
