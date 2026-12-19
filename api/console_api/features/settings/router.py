"""HTTP API for settings, mounted at /api/v1/settings.

GET  /prefs                    current user's preferences (defaults merged)
PUT  /prefs                    partial update; null clears a key; session_defaults validated against SHOW SESSION
GET  /session-properties?q=    SHOW SESSION rows, filtered by name/description; {items, total}
GET  /about                    versions, feature statuses, links
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx
from console_api.core.tags import console_tags

from .service import (
    SOURCE,
    PrefsError,
    apply_patch,
    feature_rows,
    filter_items,
    load_raw,
    save_raw,
    session_rows_to_items,
    console_version,
    unknown_session_names,
    with_defaults,
)

router = APIRouter()


class PrefsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    theme: str | None = None
    default_catalog: str | None = None
    default_schema: str | None = None
    editor_font_size: int | None = None
    session_defaults: dict[str, Any] | None = None


async def _show_session(ctx: Ctx, user: str) -> list[dict[str, Any]]:
    """Run SHOW SESSION as the user. Raises HTTPException 503 when Trino cannot answer."""
    if ctx.trino is None:
        raise HTTPException(503, "trino client is not available")
    try:
        res = await ctx.trino.execute(
            "SHOW SESSION", user=user, source=SOURCE, client_tags=console_tags("settings", kind="session")
        )
    except Exception as e:  # network, timeout, protocol
        raise HTTPException(503, f"trino unavailable: {e or e.__class__.__name__}") from e
    if res.error is not None:
        raise HTTPException(503, f"trino unavailable: {res.error.message}")
    columns = [getattr(c, "name", str(c)) for c in (res.columns or [])]
    return session_rows_to_items(columns, [list(r) for r in res.rows])


@router.get("/prefs")
async def get_prefs(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    raw = await load_raw(ctx.db, str(user))
    return {"user": str(user), "prefs": with_defaults(raw)}


@router.put("/prefs")
async def put_prefs(
    body: PrefsPatch,
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    patch = body.model_dump(exclude_unset=True)
    raw = await load_raw(ctx.db, str(user))
    try:
        new_raw = apply_patch(raw, patch)
    except PrefsError as e:
        raise HTTPException(400, str(e)) from e
    # A session default Trino does not know would fail every query, so check the names when Trino answers.
    names = list((new_raw.get("session_defaults") or {}).keys())
    if names and ctx.trino is not None:
        try:
            items = await _show_session(ctx, str(user))
        except HTTPException:
            items = None  # Trino down: save the format-valid preference anyway
        if items is not None:
            unknown = unknown_session_names(names, {i["name"] for i in items})
            if unknown:
                raise HTTPException(400, f"unknown session properties: {', '.join(unknown)}")
    await save_raw(ctx.db, str(user), new_raw)
    return {"user": str(user), "prefs": with_defaults(new_raw)}


@router.get("/session-properties")
async def session_properties(
    q: str | None = Query(default=None, max_length=200),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    items = filter_items(await _show_session(ctx, str(user)), q)
    return {"items": items, "total": len(items)}


@router.get("/about")
async def about(request: Request, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    settings = ctx.settings
    trino_version: str | None = None
    rest_get = getattr(ctx.trino, "rest_get", None)
    if rest_get is not None:
        try:
            info = await rest_get("/v1/info")
            trino_version = str((info or {}).get("nodeVersion", {}).get("version") or "") or None
        except Exception:  # Trino down: the About page still renders
            trino_version = None
    features = feature_rows(request.app.state)
    return {
        "versions": {
            "console_api": console_version(),
            "trino": trino_version,
        },
        "environment": settings.env,
        "auth_mode": settings.auth_mode,
        "public_trino_url": settings.public_trino_url,
        "features": features,
        "features_ok": sum(1 for f in features if f["status"] == "ok"),
        "links": {
            "trino_ui": f"{settings.public_trino_url.rstrip('/')}/ui",
            "api_docs": "/docs",
        },
    }
