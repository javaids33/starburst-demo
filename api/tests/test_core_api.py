"""Core endpoints, workers supervision, body limit, settings, FakeDb, optional sibling modules."""

from __future__ import annotations

import asyncio
import logging

import httpx
from fastapi import FastAPI, Request

from console_api.core.loader import supervise
from console_api.core.settings import DEV_SECRET_KEY, Settings
from console_api.main import BodyLimitMiddleware
from console_api.testing import FakeDb, app_client, make_ctx


class FakeTrinoInfo:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.calls = 0

    async def rest_get(self, path: str):
        self.calls += 1
        if self.fail:
            raise ConnectionError("down")
        assert path == "/v1/info"
        return {"nodeVersion": {"version": "484"}, "environment": "console_dev", "starting": False}


async def test_health_ok_with_trino_version():
    trino = FakeTrinoInfo()
    async with app_client([], trino=trino, env="dev") as client:
        r = await client.get("/api/v1/health")
        assert r.status_code == 200
        body = r.json()
        assert body == {
            "status": "ok",
            "db": "ok",
            "trino": "ok",
            "trino_version": "484",
            "env": "dev",
            "auth_mode": "header",
            "features": {"ok": 0, "failed": 0},
        }
        await client.get("/api/v1/health")
        assert trino.calls == 1  # cached
        pub = (await client.get("/api/v1/settings/public")).json()
        assert pub == {
            "env": "dev",
            "public_trino_url": "http://localhost:8080",
            "trino_version": "484",
            "auth_mode": "header",
        }


async def test_health_without_trino_module_is_ok():
    async with app_client([], trino=None) as client:
        body = (await client.get("/api/v1/health")).json()
        assert body["status"] == "ok" and body["trino"] == "unavailable" and body["trino_version"] is None


async def test_health_degraded_when_trino_down_and_503_when_db_down():
    async with app_client([], trino=FakeTrinoInfo(fail=True)) as client:
        r = await client.get("/api/v1/health")
        assert r.status_code == 200 and r.json()["status"] == "degraded" and r.json()["trino"] == "down"

    db = FakeDb().when("SELECT 1", error=ConnectionError("pg down"))
    db.ping = None  # force the fetchval path
    async with app_client([], db=db, trino=None) as client:
        r = await client.get("/api/v1/health")
        assert r.status_code == 503 and r.json()["db"] == "down"


async def test_health_counts_failed_features(feature_pkg, simple_feature):
    pkg = feature_pkg({"ok1": simple_feature("ok1"), "bad": "raise RuntimeError('x')\n"})
    async with app_client(["ok1", "bad"], package=pkg, trino=None) as client:
        body = (await client.get("/api/v1/health")).json()
        assert body["features"] == {"ok": 1, "failed": 1} and body["status"] == "degraded"


async def test_crashing_worker_restarts_with_backoff(caplog):
    caplog.set_level(logging.ERROR, logger="console.loader")
    calls: list[float] = []
    loop = asyncio.get_running_loop()

    async def flaky(ctx):
        calls.append(loop.time())
        if len(calls) < 4:
            raise RuntimeError(f"crash {len(calls)}")
        await asyncio.sleep(3600)

    h = supervise("t.flaky", flaky, make_ctx(), min_backoff=0.02, max_backoff=0.08)
    for _ in range(200):
        if len(calls) >= 4:
            break
        await asyncio.sleep(0.01)
    assert len(calls) == 4 and h.restarts == 3 and h.running
    assert h.delays == [0.02, 0.04, 0.08]  # exponential, capped at max_backoff
    assert calls[3] - calls[0] >= 0.1
    assert "crash 3" in (h.last_error or "")
    assert sum("crashed; restarting" in r.message for r in caplog.records) == 3
    assert any("Traceback" in r.message for r in caplog.records)
    h.task.cancel()
    try:
        await h.task
    except asyncio.CancelledError:
        pass


async def test_feature_workers_started_and_cancelled(feature_pkg):
    src = """
import asyncio
router = APIRouter()
STATE = {"ticks": 0, "cancelled": False}

async def ticker(ctx):
    try:
        while True:
            STATE["ticks"] += 1
            await asyncio.sleep(0.005)
    except asyncio.CancelledError:
        STATE["cancelled"] = True
        raise

FEATURE = Feature(id="tick", title="Tick", router=router, workers=[ticker])
"""
    import importlib

    pkg = feature_pkg({"tick": src})
    async with app_client(["tick"], package=pkg, start_workers=True) as client:
        mod = importlib.import_module(f"{pkg}.tick")
        await asyncio.sleep(0.05)
        assert mod.STATE["ticks"] > 0
        assert [h.name for h in client.app.state.worker_handles if not h.name.startswith("core.")] == ["tick.ticker"]
    assert mod.STATE["cancelled"] is True


async def test_body_limit_on_events_path():
    ctx = make_ctx(events_max_body_mb=1, max_body_mb=2)
    async with app_client([], ctx=ctx) as client:
        big = b"x" * (1024 * 1024 + 10)
        r = await client.post("/api/v1/events/trino", content=big)
        assert r.status_code == 413
        # other paths use the default limit; 1MB+ is fine there (404: no such route)
        r = await client.post("/api/v1/whatever", content=big)
        assert r.status_code == 404
        r = await client.post("/api/v1/whatever", content=b"x" * (2 * 1024 * 1024 + 1))
        assert r.status_code == 413


async def test_body_limit_streaming_without_content_length():
    app = FastAPI()

    @app.post("/echo")
    async def echo(request: Request):
        return {"n": len(await request.body())}

    app.add_middleware(BodyLimitMiddleware, limits=[("/echo", 100)])

    async def gen(n):
        for _ in range(n):
            yield b"x" * 50

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.post("/echo", content=gen(2))).json() == {"n": 100}
        assert (await c.post("/echo", content=gen(3))).status_code == 413


def test_settings_defaults_and_helpers(monkeypatch):
    monkeypatch.setenv("CONSOLE_ADMINS", "a, b")
    monkeypatch.setenv("CONSOLE_DISABLED_FEATURES", "x,y")
    s = Settings()
    assert s.admins_list == ["a", "b"] and s.disabled_features_list == ["x", "y"]
    assert s.env_map_dict == {"console_dev": "dev", "console_prod": "prod"}
    assert s.internal_sources_list == ["console-internal", "console-healthcheck"]
    assert s.trino_url == "http://trino:8080" and s.auth_mode == "header"
    assert s.secret_key == DEV_SECRET_KEY and s.uses_dev_secret
    f = s.fernet()
    assert f.decrypt(f.encrypt(b"hi")) == b"hi"


def test_get_settings_warns_on_dev_secret(caplog):
    from console_api.core.settings import get_settings

    get_settings.cache_clear()
    caplog.set_level(logging.WARNING, logger="console.settings")
    try:
        get_settings()
    finally:
        get_settings.cache_clear()
    assert any("dev default" in r.message for r in caplog.records)


async def test_fakedb_rules_and_recording():
    db = FakeDb().when(r"FROM t", [{"a": 1}, {"a": 2}]).when(r"FROM t WHERE", [{"a": 9}])
    db.when(r"UPDATE", rowcount=5).when(r"fn", lambda sql, args: [{"x": args[0]}])
    assert await db.fetch("SELECT a FROM t") == [{"a": 1}, {"a": 2}]
    assert await db.fetchrow("SELECT a FROM t WHERE a = %s", 9) == {"a": 9}  # newest rule wins
    assert await db.fetchval("select a from t") == 1
    assert await db.execute("UPDATE t SET a = 1") == 5
    assert await db.fetchval("SELECT fn(%s)", 3) == 3
    assert await db.fetch("SELECT nothing") == []
    async with db.transaction() as tx:
        await tx.execute("DELETE FROM t")
    assert await db.executemany("INSERT INTO t VALUES (%s)", [(1,), (2,)]) == 0
    assert db.executed[1] == ("SELECT a FROM t WHERE a = %s", (9,))
    assert len(db.calls("INSERT")) == 2


def test_make_ctx_settings_overrides():
    ctx = make_ctx(admins="z", env="prod")
    assert ctx.settings.admins_list == ["z"] and ctx.settings.env == "prod"
    assert ctx.bus.record is True
    ctx2 = make_ctx(settings=ctx.settings, auth_mode="session")
    assert ctx2.settings.auth_mode == "session" and ctx2.settings.env == "prod"


def test_main_app_imports_without_siblings():
    from console_api import main

    paths = set(main.app.openapi()["paths"])
    assert "/api/v1/health" in paths and "/api/v1/features" in paths and "/api/v1/settings/public" in paths
    assert main.app.router.redirect_slashes is False
