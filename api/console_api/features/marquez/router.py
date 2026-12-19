"""HTTP API for marquez, mounted at /api/v1/marquez.

GET /status   {installed, reachable, api_url, web_url, namespace, namespaces, detail}
              installed = Marquez answers; it is false (never an error) when the profile is off.
Env: CONSOLE_MARQUEZ_URL (default http://marquez-api:5000), CONSOLE_MARQUEZ_WEB_URL
(browser link, default http://localhost:3001), CONSOLE_MARQUEZ_NAMESPACE (default console).
"""

from __future__ import annotations

import os
from typing import Any

import httpx
from fastapi import APIRouter

router = APIRouter()
_transport: httpx.AsyncBaseTransport | None = None  # tests inject a mock transport


def _cfg() -> dict[str, str]:
    return {
        "api_url": os.environ.get("CONSOLE_MARQUEZ_URL", "http://marquez-api:5000").rstrip("/"),
        "web_url": os.environ.get("CONSOLE_MARQUEZ_WEB_URL", "http://localhost:3001").rstrip("/"),
        "namespace": os.environ.get("CONSOLE_MARQUEZ_NAMESPACE", "console"),
    }


async def probe(timeout: float = 2.0) -> dict[str, Any]:
    cfg = _cfg()
    out: dict[str, Any] = {
        "installed": False,
        "reachable": False,
        "api_url": cfg["api_url"],
        "web_url": cfg["web_url"],
        "namespace": cfg["namespace"],
        "namespaces": [],
        "detail": None,
    }
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=_transport) as c:
            r = await c.get(f"{cfg['api_url']}/api/v1/namespaces")
        if r.status_code != 200:
            out["detail"] = f"marquez returned HTTP {r.status_code}"
            return out
        out["installed"] = out["reachable"] = True
        out["namespaces"] = [n.get("name") for n in (r.json().get("namespaces") or []) if n.get("name")]
    except (httpx.HTTPError, ValueError) as e:
        out["detail"] = f"marquez not reachable: {type(e).__name__}"
    return out


@router.get("/status")
async def status() -> dict[str, Any]:
    return await probe()


@router.get("/status/")
async def status_slash() -> dict[str, Any]:
    return await probe()
