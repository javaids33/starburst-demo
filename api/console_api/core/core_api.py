"""Core endpoints: /api/v1/health, /api/v1/features, /api/v1/settings/public."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

log = logging.getLogger("console.core_api")

router = APIRouter(prefix="/api/v1", tags=["core"])

_TRINO_CACHE_S = 30.0


async def trino_status(app_state: Any, ctx: Any) -> tuple[str, str | None]:
    """('ok'|'starting'|'down'|'unavailable', version). Cached for 30s on app.state."""
    cached = getattr(app_state, "trino_status_cache", None)
    now = time.monotonic()
    if cached and now - cached[0] < _TRINO_CACHE_S:
        return cached[1], cached[2]
    status, version = "unavailable", None
    rest_get = getattr(getattr(ctx, "trino", None), "rest_get", None)
    if rest_get is not None:
        try:
            info = await asyncio.wait_for(rest_get("/v1/info"), 3.0)
            if hasattr(info, "json") and not isinstance(info, dict):
                info = info.json()
            info = info or {}
            nv = info.get("nodeVersion") or {}
            version = str(nv.get("version")) if isinstance(nv, dict) and nv.get("version") is not None else None
            status = "starting" if info.get("starting") else "ok"
        except Exception as e:
            log.debug("trino /v1/info failed: %s", e)
            status = "down"
    app_state.trino_status_cache = (now, status, version)
    return status, version


def _feature_counts(request: Request) -> dict[str, int]:
    states = getattr(request.app.state, "features", {}) or {}
    counts = {"ok": 0, "failed": 0}
    for st in states.values():
        if st.status in counts:
            counts[st.status] += 1
    return counts


@router.get("/health")
async def health(request: Request) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    settings = ctx.settings if ctx is not None else None
    db_ok = False
    if ctx is not None and ctx.db is not None:
        ping = getattr(ctx.db, "ping", None)
        if ping is not None:
            db_ok = bool(await ping())
        else:  # fakes
            try:
                await ctx.db.fetchval("SELECT 1")
                db_ok = True
            except Exception:
                db_ok = False
    t_status, t_version = await trino_status(request.app.state, ctx) if ctx is not None else ("unavailable", None)
    features = _feature_counts(request)
    degraded = (not db_ok) or t_status in ("down", "starting") or features["failed"] > 0
    body = {
        "status": "degraded" if degraded else "ok",
        "db": "ok" if db_ok else "down",
        "trino": t_status,
        "trino_version": t_version,
        "env": settings.env if settings else None,
        "auth_mode": settings.auth_mode if settings else None,
        "features": features,
    }
    return JSONResponse(body, status_code=200 if db_ok else 503)


@router.get("/features")
async def features(request: Request) -> list[dict[str, Any]]:
    states = getattr(request.app.state, "features", {}) or {}
    return [states[k].public() for k in sorted(states)]


@router.get("/settings/public")
async def settings_public(request: Request) -> dict[str, Any]:
    ctx = getattr(request.app.state, "ctx", None)
    if ctx is None:
        from .settings import get_settings

        s = get_settings()
        version = None
    else:
        s = ctx.settings
        _, version = await trino_status(request.app.state, ctx)
    return {
        "env": s.env,
        "public_trino_url": s.public_trino_url,
        "trino_version": version,
        "auth_mode": s.auth_mode,
    }
