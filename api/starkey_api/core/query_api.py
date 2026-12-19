"""Interactive query API: POST /api/v1/query and friends.

The router carries its own /api/v1 prefix, so main.py includes it as-is.
"""

from __future__ import annotations

import inspect
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from starkey_api.core.trino import QueryResult, get_trino

router = APIRouter(prefix="/api/v1", tags=["query"])

DEFAULT_MAX_ROWS = 1000
MAX_ROWS_LIMIT = 10000


class QueryRequest(BaseModel):
    sql: str
    catalog: str | None = None
    schema_: str | None = Field(default=None, alias="schema")
    source: str = "starkey-ui"
    client_tags: list[str] | None = None
    session: dict[str, Any] | None = None
    max_rows: int = DEFAULT_MAX_ROWS
    env: str | None = None

    model_config = {"populate_by_name": True}


def _clamp(n: int | None) -> int:
    return max(1, min(n or DEFAULT_MAX_ROWS, MAX_ROWS_LIMIT))


async def get_user(request: Request) -> str:
    """Current user via core.deps when available, else the X-Starkey-User header."""
    try:
        from starkey_api.core import deps

        res = deps.current_user(request)
        return await res if inspect.isawaitable(res) else res
    except ImportError:
        return request.headers.get("x-starkey-user") or "anonymous"


def _current_env() -> str:
    try:
        from starkey_api.core.settings import get_settings

        return get_settings().env
    except Exception:
        return "dev"


def _registry(request: Request | None) -> Any | None:
    ctx = getattr(request.app.state, "ctx", None) if request is not None else None
    return getattr(ctx, "registry", None)


async def get_client(env: str | None = None, registry: Any | None = None):
    """Trino client for the default env, or the one the environments service resolves (ctx.registry)."""
    if not env or env == _current_env():
        return get_trino()
    svc = registry.get("service", "environments") if registry is not None else None
    url = None
    if svc is not None:
        url = svc.trino_url(env)
        if inspect.isawaitable(url):
            url = await url
    if not url:
        raise HTTPException(400, f"environment {env!r} is not available")
    return get_trino(url)


async def client_dep(request: Request, env: str | None = Query(default=None)):
    """Overridable dependency (tests replace it with FakeTrino)."""
    return await get_client(env, _registry(request))


def _payload(res: QueryResult) -> dict[str, Any]:
    return {
        "query_id": res.query_id,
        "state": res.state,
        "columns": [{"name": c.name, "type": c.type} for c in res.columns],
        "rows": res.rows,
        "next_token": res.next_token,
        "stats": {"elapsed_ms": res.stats.get("elapsed_ms", 0), "rows": len(res.rows)},
        "error": None
        if res.error is None
        else {
            "message": res.error.message,
            "error_name": res.error.error_name,
            "error_type": res.error.error_type,
            "line": res.error.line,
            "column": res.error.column,
        },
        "update_type": res.update_type,
        "set_session": res.set_session,
        "reset_session": res.reset_session,
    }


@router.post("/query")
async def run_query(body: QueryRequest, request: Request, user: str = Depends(get_user)):
    override = request.app.dependency_overrides.get(client_dep)
    client = (override() if override else await get_client(body.env, _registry(request)))
    if inspect.isawaitable(client):
        client = await client
    res = await client.start(
        body.sql, user=user, source=body.source, catalog=body.catalog, schema=body.schema_,
        client_tags=body.client_tags, session=body.session, max_rows=_clamp(body.max_rows),
    )
    return _payload(res)


@router.get("/query/{query_id}/results")
async def query_results(query_id: str, token: str, max_rows: int = DEFAULT_MAX_ROWS,
                        client=Depends(client_dep), user: str = Depends(get_user)):
    return _payload(await client.fetch_page(query_id, token, _clamp(max_rows)))


@router.delete("/query/{query_id}")
async def cancel_query(query_id: str, client=Depends(client_dep), user: str = Depends(get_user)):
    return {"query_id": query_id, "cancelled": bool(await client.cancel(query_id))}


@router.get("/query/{query_id}/info")
async def query_info(query_id: str, client=Depends(client_dep), user: str = Depends(get_user)):
    info = await client.get_query_info(query_id)
    if info is None:
        raise HTTPException(404, "query not found")
    return info
