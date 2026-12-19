"""LLM providers. Each `complete` returns {text, input_tokens, output_tokens, latency_ms}.

API keys are only ever placed in request headers; they are never logged or put in error messages.
"""

from __future__ import annotations

import re
import time
from typing import Any, Protocol

import httpx

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-5"
DEFAULT_OLLAMA_MODEL = "qwen2.5-coder:7b"
DEFAULT_OLLAMA_URL = "http://ollama:11434"
TIMEOUT_S = 120.0


class LLMUnavailable(Exception):
    """Provider not configured, unreachable or returned an error. Message is safe to show (no secrets)."""


class Provider(Protocol):
    name: str
    model: str

    async def complete(
        self, system: str, messages: list[dict[str, str]], max_tokens: int, json_mode: bool
    ) -> dict[str, Any]: ...


def _result(text: str, i: int, o: int, started: float) -> dict[str, Any]:
    return {
        "text": text,
        "input_tokens": int(i or 0),
        "output_tokens": int(o or 0),
        "latency_ms": int((time.monotonic() - started) * 1000),
    }


async def _post(client: httpx.AsyncClient | None, url: str, headers: dict[str, str], body: dict[str, Any], what: str):
    try:
        if client is not None:
            r = await client.post(url, headers=headers, json=body, timeout=TIMEOUT_S)
        else:
            async with httpx.AsyncClient(timeout=TIMEOUT_S) as c:
                r = await c.post(url, headers=headers, json=body)
    except httpx.HTTPError as e:
        raise LLMUnavailable(f"{what} unreachable: {type(e).__name__}") from None
    if r.status_code >= 400:
        raise LLMUnavailable(f"{what} returned HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError:
        raise LLMUnavailable(f"{what} returned invalid JSON") from None


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self, api_key: str, model: str = "", client: httpx.AsyncClient | None = None, url: str = ANTHROPIC_URL
    ):
        self._key = api_key
        self.model = model or DEFAULT_ANTHROPIC_MODEL
        self._client = client
        self._url = url

    async def complete(self, system, messages, max_tokens, json_mode):
        started = time.monotonic()
        sys_text = system or ""
        if json_mode:
            sys_text = (sys_text + "\n\nRespond with a single valid JSON value and nothing else.").strip()
        body: dict[str, Any] = {"model": self.model, "max_tokens": max_tokens, "messages": messages}
        if sys_text:
            body["system"] = sys_text
        headers = {"x-api-key": self._key, "anthropic-version": ANTHROPIC_VERSION, "content-type": "application/json"}
        data = await _post(self._client, self._url, headers, body, "anthropic")
        text = "".join(b.get("text", "") for b in data.get("content") or [] if b.get("type") == "text")
        u = data.get("usage") or {}
        return _result(text, u.get("input_tokens"), u.get("output_tokens"), started)


class OllamaProvider:
    name = "ollama"

    def __init__(self, base_url: str = DEFAULT_OLLAMA_URL, model: str = "", client: httpx.AsyncClient | None = None):
        self._base = (base_url or DEFAULT_OLLAMA_URL).rstrip("/")
        self.model = model or DEFAULT_OLLAMA_MODEL
        self._client = client

    async def complete(self, system, messages, max_tokens, json_mode):
        started = time.monotonic()
        msgs = ([{"role": "system", "content": system}] if system else []) + list(messages)
        body: dict[str, Any] = {"model": self.model, "messages": msgs, "max_tokens": max_tokens, "stream": False}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        data = await _post(self._client, f"{self._base}/v1/chat/completions", {}, body, "ollama")
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise LLMUnavailable("ollama returned an unexpected response") from None
        u = data.get("usage") or {}
        return _result(text, u.get("prompt_tokens"), u.get("completion_tokens"), started)


# (regex on the last user message, canned text); first match wins.
STUB_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(select|sql|query|rows?)\b", re.I), "SELECT 1"),
    (re.compile(r"\b(owner|contact|producer|tag)s?\b", re.I), "stub: no suggestion"),
]
STUB_DEFAULT = "stub response"


class StubProvider:
    name = "stub"
    model = "stub"

    async def complete(self, system, messages, max_tokens, json_mode):
        started = time.monotonic()
        prompt = messages[-1]["content"] if messages else ""
        text = next((t for rx, t in STUB_RULES if rx.search(prompt)), STUB_DEFAULT)
        if json_mode:
            import json

            text = json.dumps({"text": text})
        return _result(text, max(1, len(prompt) // 4), max(1, len(text) // 4), started)
