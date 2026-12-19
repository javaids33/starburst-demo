"""marquez unit tests: status probe with a mocked Marquez."""

from __future__ import annotations

import importlib

import httpx

from console_api.testing.db import app_client

r = importlib.import_module("console_api.features.marquez.router")


def _patch(monkeypatch, handler):
    monkeypatch.setattr(r, "_transport", httpx.MockTransport(handler))


async def test_status_reachable(monkeypatch):
    _patch(monkeypatch, lambda req: httpx.Response(200, json={"namespaces": [{"name": "console"}]}))
    async with app_client(["marquez"]) as c:
        for path in ("/api/v1/marquez/status", "/api/v1/marquez/status/"):
            body = (await c.get(path)).json()
            assert body["installed"] and body["reachable"]
            assert body["namespaces"] == ["console"]
            assert body["web_url"] == "http://localhost:3001"


async def test_status_unreachable_is_not_an_error(monkeypatch):
    def boom(req):
        raise httpx.ConnectError("down")

    _patch(monkeypatch, boom)
    async with app_client(["marquez"]) as c:
        resp = await c.get("/api/v1/marquez/status")
        assert resp.status_code == 200
        assert resp.json()["installed"] is False
        assert "not reachable" in resp.json()["detail"]


async def test_status_http_error(monkeypatch):
    _patch(monkeypatch, lambda req: httpx.Response(503))
    body = await r.probe()
    assert body["reachable"] is False and "503" in body["detail"]


def test_env_override(monkeypatch):
    monkeypatch.setenv("CONSOLE_MARQUEZ_URL", "http://x:1/")
    assert r._cfg()["api_url"] == "http://x:1"
