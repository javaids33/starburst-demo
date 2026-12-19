"""/api/v1/nl2sql_assistant

POST /ask       {question, catalog?, schema?, conversation_id?}
                -> {id, sql, explanation, validated, attempts, tables, provider, latency_ms}
POST /feedback  {id, value in -1|0|1}
GET  /history   own history (admins see all), {items, total}
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import User, current_user, get_ctx, is_admin
from console_api.features.llm_gateway.providers import LLMUnavailable
from console_api.features.llm_gateway.service import RateLimited

from .assistant import ask as run_ask

router = APIRouter()


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    catalog: str | None = None
    schema_: str | None = Field(default=None, alias="schema")
    conversation_id: str | None = None

    model_config = {"populate_by_name": True}


class FeedbackIn(BaseModel):
    id: str
    value: int = Field(ge=-1, le=1)


@router.post("/ask")
@router.post("/ask/")
async def ask(body: AskIn, ctx: Ctx = Depends(get_ctx), user: User = Depends(current_user)) -> dict[str, Any]:
    llm = ctx.registry.service("llm")
    if llm is None:
        raise HTTPException(503, "LLM gateway is not available; enable llm_gateway and set CONSOLE_LLM_PROVIDER")
    if ctx.trino is None:
        raise HTTPException(503, "Trino client is not available")
    try:
        return await run_ask(
            ctx, llm, ctx.registry.service("nl2sql_context"),
            user=str(user), question=body.question.strip(), catalog=body.catalog,
            schema=body.schema_, conversation_id=body.conversation_id,
        )
    except LLMUnavailable as e:
        raise HTTPException(503, str(e)) from None
    except RateLimited as e:
        raise HTTPException(429, str(e)) from None


@router.post("/feedback")
@router.post("/feedback/")
async def feedback(body: FeedbackIn, ctx: Ctx = Depends(get_ctx), user: User = Depends(current_user)) -> dict[str, Any]:
    row = await ctx.db.fetchrow("SELECT user_name FROM nl2sql_assistant_history WHERE id = %s", body.id)
    if row is None or (row["user_name"] != str(user) and not is_admin(user, ctx.settings)):
        raise HTTPException(404, "no such answer")
    await ctx.db.execute("UPDATE nl2sql_assistant_history SET feedback = %s WHERE id = %s", body.value, body.id)
    return {"id": body.id, "value": body.value}


@router.get("/history")
@router.get("/history/")
async def history(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    conversation_id: str | None = None,
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    where, args = [], []
    if not is_admin(user, ctx.settings):
        where.append("user_name = %s")
        args.append(str(user))
    if conversation_id:
        where.append("conversation_id = %s")
        args.append(conversation_id)
    w = (" WHERE " + " AND ".join(where)) if where else ""
    total = await ctx.db.fetchval("SELECT count(*) FROM nl2sql_assistant_history" + w, *args)
    items = await ctx.db.fetch(
        "SELECT id, user_name, conversation_id, question, sql, validated, provider, latency_ms, tokens, feedback, "
        "created_at FROM nl2sql_assistant_history" + w + " ORDER BY created_at DESC LIMIT %s OFFSET %s",
        *args, limit, offset,
    )
    return {"items": items, "total": int(total or 0)}
