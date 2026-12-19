"""HTTP API for llm_gateway, mounted at /api/v1/llm_gateway.

GET  /status      provider, model, configured, daily limit (any user)
POST /complete    admin; {system, prompt, json_mode, max_tokens} -> {text, ...}; 503 when no provider
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import User, get_ctx, require_admin

from .service import LLMService, LLMUnavailable, RateLimited

router = APIRouter()


class CompleteIn(BaseModel):
    system: str = ""
    prompt: str = Field(min_length=1)
    json_mode: bool = False
    max_tokens: int = Field(default=1024, ge=1, le=8192)


def _svc(ctx: Ctx) -> LLMService:
    return ctx.registry.service("llm") or LLMService(ctx.db)


@router.get("/status")
async def status(ctx: Ctx = Depends(get_ctx)):
    return await _svc(ctx).status()


@router.post("/complete")
async def complete(body: CompleteIn, ctx: Ctx = Depends(get_ctx), user: User = Depends(require_admin)):
    try:
        return await _svc(ctx).complete(
            body.system,
            [{"role": "user", "content": body.prompt}],
            body.max_tokens,
            body.json_mode,
            user=str(user),
        )
    except LLMUnavailable as e:
        raise HTTPException(503, str(e)) from None
    except RateLimited as e:
        raise HTTPException(429, str(e)) from None
