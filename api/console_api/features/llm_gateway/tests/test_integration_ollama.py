"""Needs the `ai` compose profile (ollama on :11434 with the model pulled)."""

import os

import httpx
import pytest

from console_api.features.llm_gateway.providers import OllamaProvider

pytestmark = pytest.mark.integration


async def test_ollama_returns_text():
    url = os.environ.get("CONSOLE_OLLAMA_URL", "http://localhost:11434")
    try:
        async with httpx.AsyncClient() as c:
            await c.get(f"{url}/api/tags", timeout=2)
    except httpx.HTTPError:
        pytest.skip("ollama not running (docker compose --profile ai)")
    r = await OllamaProvider(url).complete("", [{"role": "user", "content": "Say hi in one word."}], 16, False)
    assert r["text"].strip()
