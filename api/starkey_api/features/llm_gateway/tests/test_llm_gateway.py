"""llm_gateway unit tests: httpx mocked per provider, stub, none->503, rate limit, no key in logs."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from starkey_api.features.llm_gateway.providers import AnthropicProvider, LLMUnavailable, OllamaProvider
from starkey_api.features.llm_gateway.service import LLMService, RateLimited
from starkey_api.testing.db import FakeDb, app_client

SECRET = "sk-ant-SUPERSECRET123"
MSGS = [{"role": "user", "content": "hello"}]


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in (
        "STARKEY_LLM_PROVIDER",
        "ANTHROPIC_API_KEY",
        "STARKEY_LLM_MODEL",
        "STARKEY_OLLAMA_URL",
        "STARKEY_LLM_DAILY_LIMIT",
    ):
        monkeypatch.delenv(k, raising=False)


async def test_anthropic_request_and_parse():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["h"] = req.headers
        seen["b"] = json.loads(req.content)
        return httpx.Response(
            200, json={"content": [{"type": "text", "text": "hi"}], "usage": {"input_tokens": 3, "output_tokens": 2}}
        )

    p = AnthropicProvider(SECRET, "m1", _client(handler))
    r = await p.complete("be nice", MSGS, 50, True)
    assert r["text"] == "hi" and r["input_tokens"] == 3 and r["output_tokens"] == 2 and "latency_ms" in r
    assert seen["h"]["x-api-key"] == SECRET and seen["h"]["anthropic-version"]
    assert seen["b"]["model"] == "m1" and seen["b"]["max_tokens"] == 50 and "JSON" in seen["b"]["system"]


async def test_ollama_request_and_parse():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["b"] = json.loads(req.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "yo"}}], "usage": {"prompt_tokens": 4, "completion_tokens": 1}},
        )

    p = OllamaProvider("http://ollama:11434/", "", _client(handler))
    r = await p.complete("sys", MSGS, 10, True)
    assert r["text"] == "yo" and r["input_tokens"] == 4
    assert seen["url"] == "http://ollama:11434/v1/chat/completions"
    assert seen["b"]["messages"][0] == {"role": "system", "content": "sys"}
    assert seen["b"]["response_format"] == {"type": "json_object"}


async def test_http_error_is_unavailable_without_key():
    p = AnthropicProvider(SECRET, "", _client(lambda r: httpx.Response(401, json={"error": "x"})))
    with pytest.raises(LLMUnavailable) as e:
        await p.complete("", MSGS, 5, False)
    assert SECRET not in str(e.value) and "401" in str(e.value)


async def test_stub_canned_text(monkeypatch):
    monkeypatch.setenv("STARKEY_LLM_PROVIDER", "stub")
    svc = LLMService(FakeDb())
    r = await svc.complete("", [{"role": "user", "content": "write a SQL query"}])
    assert r["text"] == "SELECT 1"
    assert (await svc.complete("", MSGS))["text"] == "stub response"
    assert (await svc.status())["configured"] is True


async def test_none_returns_503_with_message():
    async with app_client(["llm_gateway"], user="admin", db=FakeDb()) as c:
        r = await c.post("/api/v1/llm_gateway/complete", json={"prompt": "hi"})
        s = await c.get("/api/v1/llm_gateway/status")
    assert r.status_code == 503 and "STARKEY_LLM_PROVIDER" in r.json()["detail"]
    assert s.json()["provider"] == "none" and s.json()["configured"] is False


async def test_anthropic_without_key_503(monkeypatch):
    monkeypatch.setenv("STARKEY_LLM_PROVIDER", "anthropic")
    async with app_client(["llm_gateway"], user="admin", db=FakeDb()) as c:
        r = await c.post("/api/v1/llm_gateway/complete", json={"prompt": "hi"})
    assert r.status_code == 503 and "ANTHROPIC_API_KEY" in r.json()["detail"]


async def test_complete_requires_admin(monkeypatch):
    monkeypatch.setenv("STARKEY_LLM_PROVIDER", "stub")
    async with app_client(["llm_gateway"], user="bob", db=FakeDb()) as c:
        r = await c.post("/api/v1/llm_gateway/complete", json={"prompt": "hi"})
    assert r.status_code == 403


async def test_complete_stub_via_api_counts_usage(monkeypatch):
    monkeypatch.setenv("STARKEY_LLM_PROVIDER", "stub")
    db = FakeDb().when(r"INSERT INTO llm_gateway_usage", rows=[{"requests": 1}])
    async with app_client(["llm_gateway"], user="admin", db=db) as c:
        r = await c.post("/api/v1/llm_gateway/complete", json={"prompt": "give me sql"})
    assert r.status_code == 200 and r.json()["text"] == "SELECT 1"
    assert db.calls(r"UPDATE llm_gateway_usage")


async def test_rate_limit(monkeypatch):
    monkeypatch.setenv("STARKEY_LLM_PROVIDER", "stub")
    monkeypatch.setenv("STARKEY_LLM_DAILY_LIMIT", "2")
    db = FakeDb().when(r"INSERT INTO llm_gateway_usage", rows=[{"requests": 3}])
    with pytest.raises(RateLimited):
        await LLMService(db).complete("", MSGS, user="alice")
    async with app_client(["llm_gateway"], user="admin", db=db) as c:
        r = await c.post("/api/v1/llm_gateway/complete", json={"prompt": "hi"})
    assert r.status_code == 429


async def test_registered_service_and_no_key_in_logs(monkeypatch, caplog):
    monkeypatch.setenv("STARKEY_LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    caplog.set_level(logging.DEBUG)
    async with app_client(["llm_gateway"], user="admin", db=FakeDb()) as c:
        svc = c.ctx.registry.service("llm")
        assert svc is not None
        st = await svc.status()
        r = await c.get("/api/v1/llm_gateway/status")
    assert SECRET not in json.dumps(st) and SECRET not in r.text
    assert SECRET not in caplog.text
