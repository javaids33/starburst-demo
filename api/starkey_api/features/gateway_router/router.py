"""HTTP API: /api/v1/gateway_router (status, rules preview, sync-rules). Sync is admin only."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException

from starkey_api.core.context import Ctx
from starkey_api.core.deps import get_ctx, require_admin

from .rules import build_rules, render_yaml

log = logging.getLogger("starkey.gateway_router")
router = APIRouter()

DEFAULT_GATEWAY_URL = "http://gateway:8080"
DEFAULT_RULES_FILE = "/gateway-rules/routing_rules.yml"
PUBLIC_GATEWAY_URL = "http://localhost:8090"


def gateway_url() -> str:
    return os.environ.get("STARKEY_GATEWAY_URL", DEFAULT_GATEWAY_URL).rstrip("/")


def rules_file() -> Path:
    return Path(os.environ.get("STARKEY_GATEWAY_RULES_FILE", DEFAULT_RULES_FILE))


async def fetch_backends() -> list[dict[str, Any]]:
    """Backends registered in the gateway (its public API). Raises httpx.HTTPError when unreachable."""
    async with httpx.AsyncClient(timeout=3.0) as c:
        r = await c.get(f"{gateway_url()}/api/public/backends")
        r.raise_for_status()
        data = r.json()
    return data if isinstance(data, list) else []


async def _classifier_rules(ctx: Ctx) -> list[dict[str, Any]]:
    return await ctx.db.fetch("SELECT * FROM workload_classifier_rules ORDER BY priority, id")


def _read_file(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


@router.get("/rules")
@router.get("/rules/")
async def rules(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    built, skipped = build_rules(await _classifier_rules(ctx))
    return {"items": built, "total": len(built), "skipped": skipped, "yaml": render_yaml(built)}


@router.get("")
@router.get("/", include_in_schema=False)
@router.get("/status")
@router.get("/status/", include_in_schema=False)
async def status(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    built, skipped = build_rules(await _classifier_rules(ctx))
    expected = render_yaml(built)
    path = rules_file()
    current = _read_file(path)
    backends: list[dict[str, Any]] = []
    reachable, error = True, None
    try:
        backends = [
            {
                "name": b.get("name"),
                "proxy_to": b.get("proxyTo"),
                "routing_group": b.get("routingGroup"),
                "active": b.get("active"),
                "external_url": b.get("externalUrl"),
            }
            for b in await fetch_backends()
        ]
    except (httpx.HTTPError, ValueError) as e:
        reachable, error = False, f"{type(e).__name__}: {e}"
    return {
        "enabled": reachable,
        "gateway_url": PUBLIC_GATEWAY_URL,
        "error": error,
        "backends": backends,
        "rules": built,
        "skipped": skipped,
        "rules_file": str(path),
        "rules_file_exists": current is not None,
        "in_sync": current == expected,
    }


@router.post("/sync-rules")
@router.post("/sync-rules/", include_in_schema=False)
async def sync_rules(ctx: Ctx = Depends(get_ctx), user: Any = Depends(require_admin)) -> dict[str, Any]:
    built, skipped = build_rules(await _classifier_rules(ctx))
    text = render_yaml(built)
    path = rules_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)  # atomic so the gateway never reads a half-written file
    except OSError as e:
        log.warning("gateway rules write failed: %s", e)
        raise HTTPException(503, f"cannot write rules file {path}: {e}") from e
    await ctx.db.execute(
        "INSERT INTO gateway_router_syncs (actor, rule_count, skipped, path) VALUES (%s, %s, %s, %s)",
        (str(user), len(built), len(skipped), str(path)),
    )
    return {"written": True, "path": str(path), "rule_count": len(built), "skipped": skipped, "yaml": text}
