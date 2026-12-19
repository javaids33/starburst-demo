"""/api/v1/nl2sql_eval (admin only)

GET  /cases                   seeded questions, {items, total}
POST /runs {case_ids?}        start a background run, 202 {id, state, total}
GET  /status                  {configured, provider, model, message}: whether an LLM provider is set up
GET  /runs                    runs newest first, {items, total}
GET  /runs/{id}               one run with its per-case results: {...run, results: [...], total_results}
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import User, effective_run_as, get_ctx, require_admin

from .evaluate import Asker, assistant_asker, execute_run

router = APIRouter()

# Tests and embedders may replace the asker; None means the real nl2sql_assistant flow.
_asker_override: Asker | None = None
_TASKS: set[asyncio.Task[Any]] = set()


def set_asker(fn: Asker | None) -> None:
    global _asker_override
    _asker_override = fn


def _spawn(coro: Any) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return task


async def provider_status(ctx: Ctx) -> dict[str, Any]:
    llm = ctx.registry.service("llm")
    if llm is None:
        return {"configured": False, "provider": None, "model": None,
                "message": "llm_gateway is not available; set CONSOLE_LLM_PROVIDER"}
    try:
        st = await llm.status()
    except Exception as e:  # an unreadable status is treated as unconfigured
        return {"configured": False, "provider": None, "model": None, "message": f"LLM status failed: {e}"[:300]}
    return {"configured": bool(st.get("configured")), "provider": st.get("provider"),
            "model": st.get("model"), "message": st.get("message")}


@router.get("/status")
async def status(ctx: Ctx = Depends(get_ctx), _: User = Depends(require_admin)) -> dict[str, Any]:
    return await provider_status(ctx)


class RunIn(BaseModel):
    case_ids: list[str] | None = Field(default=None, max_length=500)


@router.get("/cases")
@router.get("/cases/")
async def list_cases(ctx: Ctx = Depends(get_ctx), _: User = Depends(require_admin)) -> dict[str, Any]:
    items = await ctx.db.fetch(
        "SELECT id, question, gold_sql, catalog, schema FROM nl2sql_eval_cases ORDER BY id"
    )
    return {"items": items, "total": len(items)}


@router.post("/runs", status_code=202)
@router.post("/runs/", status_code=202)
async def start_run(
    body: RunIn | None = None,
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(require_admin),
) -> dict[str, Any]:
    ids = (body.case_ids if body else None) or None
    if ids:
        cases = await ctx.db.fetch(
            "SELECT id, question, gold_sql, catalog, schema FROM nl2sql_eval_cases WHERE id = ANY(%s) ORDER BY id",
            ids,
        )
    else:
        cases = await ctx.db.fetch(
            "SELECT id, question, gold_sql, catalog, schema FROM nl2sql_eval_cases ORDER BY id"
        )
    if not cases:
        raise HTTPException(400, "no evaluation cases to run")
    if _asker_override is None:
        st = await provider_status(ctx)
        if not st["configured"]:
            raise HTTPException(
                409, f"No LLM provider is configured, so nothing can be evaluated. {st['message'] or ''}".strip()
            )
    run_id = uuid.uuid4().hex
    run_as = effective_run_as(user, None, ctx.settings)
    await ctx.db.execute(
        "INSERT INTO nl2sql_eval_runs (id, run_as, state, total) VALUES (%s, %s, 'running', %s)",
        run_id, run_as, len(cases),
    )
    asker = _asker_override or assistant_asker
    _spawn(execute_run(ctx, run_id, run_as=run_as, asker=asker, cases=[dict(c) for c in cases]))
    return {"id": run_id, "state": "running", "total": len(cases)}


@router.get("/runs")
@router.get("/runs/")
async def list_runs(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
    _: User = Depends(require_admin),
) -> dict[str, Any]:
    total = await ctx.db.fetchval("SELECT count(*) FROM nl2sql_eval_runs")
    items = await ctx.db.fetch(
        "SELECT id, provider, model, run_as, state, total, started_at, finished_at, accuracy, validated_rate, "
        "avg_latency_ms, error FROM nl2sql_eval_runs ORDER BY started_at DESC LIMIT %s OFFSET %s",
        limit, offset,
    )
    return {"items": items, "total": int(total or 0)}


@router.get("/runs/{run_id}")
async def get_run(run_id: str, ctx: Ctx = Depends(get_ctx), _: User = Depends(require_admin)) -> dict[str, Any]:
    run = await ctx.db.fetchrow(
        "SELECT id, provider, model, run_as, state, total, started_at, finished_at, accuracy, validated_rate, "
        "avg_latency_ms, error FROM nl2sql_eval_runs WHERE id = %s",
        run_id,
    )
    if run is None:
        raise HTTPException(404, "no such run")
    results = await ctx.db.fetch(
        "SELECT r.case_id, c.question, c.gold_sql, r.generated_sql, r.validated, r.match, r.error, r.latency_ms "
        "FROM nl2sql_eval_results r JOIN nl2sql_eval_cases c ON c.id = r.case_id "
        "WHERE r.run_id = %s ORDER BY r.case_id",
        run_id,
    )
    return {**run, "results": results, "total_results": len(results)}
