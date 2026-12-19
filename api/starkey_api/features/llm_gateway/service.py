"""The `llm` service: complete() and status(), plus the per-user daily rate limit."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any

from .providers import (
    DEFAULT_OLLAMA_URL,
    AnthropicProvider,
    LLMUnavailable,
    OllamaProvider,
    Provider,
    StubProvider,
)

FEATURE_ID = "llm_gateway"
DEFAULT_DAILY_LIMIT = 200
PROVIDERS = ("anthropic", "ollama", "stub", "none")

__all__ = ["LLMService", "LLMUnavailable", "RateLimited", "build_provider", "startup"]


class RateLimited(Exception):
    pass


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def provider_name() -> str:
    p = _env("STARKEY_LLM_PROVIDER", "none").lower()
    return p if p in PROVIDERS else "none"


def build_provider(client: Any = None) -> Provider:
    """Provider from env (read at call time so config changes apply without restart)."""
    name = provider_name()
    model = _env("STARKEY_LLM_MODEL")
    if name == "anthropic":
        key = _env("ANTHROPIC_API_KEY")
        if not key:
            raise LLMUnavailable("STARKEY_LLM_PROVIDER=anthropic but ANTHROPIC_API_KEY is not set")
        return AnthropicProvider(key, model, client)
    if name == "ollama":
        return OllamaProvider(_env("STARKEY_OLLAMA_URL", DEFAULT_OLLAMA_URL), model, client)
    if name == "stub":
        return StubProvider()
    raise LLMUnavailable(
        "No LLM provider configured. Set STARKEY_LLM_PROVIDER to anthropic (plus ANTHROPIC_API_KEY), "
        "ollama (start it with `docker compose --profile ai up`) or stub."
    )


def daily_limit() -> int:
    try:
        return int(_env("STARKEY_LLM_DAILY_LIMIT", str(DEFAULT_DAILY_LIMIT)))
    except ValueError:
        return DEFAULT_DAILY_LIMIT


class LLMService:
    def __init__(self, db: Any, client: Any = None) -> None:
        self._db = db
        self._client = client

    async def status(self) -> dict[str, Any]:
        name = provider_name()
        out: dict[str, Any] = {
            "provider": name,
            "configured": False,
            "model": None,
            "daily_limit": daily_limit(),
            "message": None,
        }
        try:
            p = build_provider(self._client)
            out.update(configured=True, model=p.model)
        except LLMUnavailable as e:
            out["message"] = str(e)
        return out

    async def _count(self, user: str) -> None:
        day = datetime.now(UTC).date()
        n = await self._db.fetchval(
            "INSERT INTO llm_gateway_usage (user_name, day, requests, tokens) VALUES ($1, $2, 1, 0) "
            "ON CONFLICT (user_name, day) DO UPDATE SET requests = llm_gateway_usage.requests + 1 "
            "RETURNING requests",
            user,
            day,
        )
        if n is not None and int(n) > daily_limit():
            raise RateLimited(f"daily LLM request limit of {daily_limit()} reached for {user}")

    async def _add_tokens(self, user: str, tokens: int) -> None:
        await self._db.execute(
            "UPDATE llm_gateway_usage SET tokens = tokens + $3 WHERE user_name = $1 AND day = $2",
            user,
            datetime.now(UTC).date(),
            tokens,
        )

    async def complete(
        self,
        system: str = "",
        messages: list[dict[str, str]] | None = None,
        max_tokens: int = 1024,
        json_mode: bool = False,
        user: str | None = None,
    ) -> dict[str, Any]:
        """-> {text, input_tokens, output_tokens, latency_ms}. Raises LLMUnavailable / RateLimited.

        When `user` is given the call counts against that user's daily limit.
        """
        provider = build_provider(self._client)
        if user:
            await self._count(user)
        res = await provider.complete(system or "", list(messages or []), max_tokens, json_mode)
        if user:
            await self._add_tokens(user, res["input_tokens"] + res["output_tokens"])
        return res


async def startup(ctx: Any) -> None:
    ctx.registry.register("service", "llm", LLMService(ctx.db))
