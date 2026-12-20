"""Request ids: X-Request-Id in/out, console.access line, rid:<id> Trino client tag, console.trino line."""

from __future__ import annotations

import logging

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from console_api.core import reqlog
from console_api.core.reqlog import RequestIdMiddleware, current_request_id, set_request_id
from console_api.core.trino import TrinoClient, _hdr

B = "http://trino:8080"


def _app() -> FastAPI:
    app = FastAPI()

    @app.get("/api/v1/thing")
    async def thing(request: Request):
        request.state.console_user = "resolved-user"
        return {"rid": current_request_id()}

    @app.get("/api/v1/plain")
    async def plain():
        return {"rid": current_request_id()}

    @app.get("/api/v1/health")
    async def health():
        return {"status": "ok"}

    @app.post("/api/v1/events/trino")
    async def ingest(request: Request):
        if (await request.body()) == b"bad":
            return JSONResponse({}, status_code=400)
        return {"ok": True}

    app.add_middleware(RequestIdMiddleware)
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _access(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "console.access"]


async def test_generates_id_sets_header_contextvar_and_logs(caplog):
    caplog.set_level(logging.INFO, logger="console.access")
    async with _client(_app()) as c:
        r = await c.get("/api/v1/thing?x=1&y=2", headers={"X-Console-User": "alice"})
    rid = r.headers["x-request-id"]
    assert len(rid) == 12 and r.json() == {"rid": rid}
    [line] = _access(caplog)
    assert line.startswith(f"rid={rid} user=resolved-user method=GET path=/api/v1/thing?x=1&y=2 status=200 ms=")
    assert current_request_id() is None  # reset after the request


async def test_echoes_valid_incoming_id_and_falls_back_to_header_user(caplog):
    caplog.set_level(logging.INFO, logger="console.access")
    async with _client(_app()) as c:
        r = await c.get("/api/v1/plain", headers={"X-Request-Id": "demo-42", "X-Console-User": "alice"})
        r2 = await c.get("/api/v1/plain", headers={"X-Request-Id": "bad id,with\ncomma"})
        r3 = await c.get("/api/v1/nope")
    assert r.headers["x-request-id"] == "demo-42" and r.json() == {"rid": "demo-42"}
    assert r2.headers["x-request-id"] != "bad id,with\ncomma" and len(r2.headers["x-request-id"]) == 12
    lines = _access(caplog)
    assert lines[0].startswith("rid=demo-42 user=alice method=GET path=/api/v1/plain status=200")
    assert f"rid={r2.headers['x-request-id']} user=- " in lines[1]
    assert r3.status_code == 404 and "path=/api/v1/nope status=404" in lines[2]


async def test_quiet_paths_only_logged_on_error(caplog):
    caplog.set_level(logging.INFO, logger="console.access")
    async with _client(_app()) as c:
        ok = await c.get("/api/v1/health")
        await c.post("/api/v1/events/trino", content=b"{}")
        await c.post("/api/v1/events/trino", content=b"bad")
    assert "x-request-id" in ok.headers  # still gets an id, just no access line
    lines = _access(caplog)
    assert len(lines) == 1 and "path=/api/v1/events/trino status=400" in lines[0]


async def test_main_app_has_middleware():
    from console_api.testing import app_client

    async with app_client([]) as c:
        r = await c.get("/api/v1/features", headers={"X-Request-Id": "abc"})
    assert r.headers["x-request-id"] == "abc"


# ---- Trino client propagation ---------------------------------------------------------------


def test_hdr_adds_rid_tag_and_keeps_existing_tags():
    token = reqlog._rid.set("r123")
    try:
        h = _hdr("bob", "src", client_tags=["a", "b:c"])
        assert h["X-Trino-Client-Tags"] == "a,b:c,rid:r123"
        assert _hdr("bob", client_tags=["rid:r123"])["X-Trino-Client-Tags"] == "rid:r123"  # no duplicate
        assert _hdr("bob")["X-Trino-Client-Tags"] == "rid:r123"
    finally:
        reqlog._rid.reset(token)
    assert "X-Trino-Client-Tags" not in _hdr("bob")  # outside a request: no tag
    assert _hdr("bob", client_tags=["a"])["X-Trino-Client-Tags"] == "a"


def _finished_client(seen: list[httpx.Request]) -> TrinoClient:
    def h(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(
            200,
            json={
                "id": "20261219_000000_00001_abcde",
                "columns": [{"name": "a", "type": "integer"}],
                "data": [[1]],
                "stats": {"state": "FINISHED", "elapsedTimeMillis": 3},
            },
        )

    return TrinoClient(B, transport=httpx.MockTransport(h))


async def test_execute_and_start_tag_and_log(caplog):
    caplog.set_level(logging.INFO, logger="console.trino")
    seen: list[httpx.Request] = []
    c = _finished_client(seen)
    token = reqlog._rid.set("req9")
    try:
        await c.execute("SELECT\n  1   AS a", user="bob", source="console-ui", client_tags=["x"])
        await c.start("SELECT 2", user="carol", source="dag")
    finally:
        reqlog._rid.reset(token)
    await c.execute("SELECT 3", user="w", source="worker")  # background: no tag, rid=-
    await c.aclose()
    assert seen[0].headers["x-trino-client-tags"] == "x,rid:req9"
    assert seen[1].headers["x-trino-client-tags"] == "rid:req9"
    assert "x-trino-client-tags" not in seen[2].headers
    lines = [r.getMessage() for r in caplog.records if r.name == "console.trino"]
    assert lines == [
        "rid=req9 trino_query_id=20261219_000000_00001_abcde source=console-ui user=bob state=FINISHED "
        "sql=SELECT 1 AS a",
        "rid=req9 trino_query_id=20261219_000000_00001_abcde source=dag user=carol state=FINISHED sql=SELECT 2",
        "rid=- trino_query_id=20261219_000000_00001_abcde source=worker user=w state=FINISHED sql=SELECT 3",
    ]


async def test_query_api_end_to_end_tags_trino_with_response_id(caplog):
    """POST /api/v1/query through the real app + real TrinoClient: the response id is the Trino client tag."""
    from console_api.core import query_api
    from console_api.testing import app_client

    caplog.set_level(logging.INFO)
    seen: list[httpx.Request] = []
    client = _finished_client(seen)
    async with app_client([], headers={"X-Console-User": "admin"}) as c:
        c.app.dependency_overrides[query_api.client_dep] = lambda: client
        r = await c.post("/api/v1/query", json={"sql": "SELECT 1"})
    await client.aclose()
    rid = r.headers["x-request-id"]
    assert r.status_code == 200 and seen[0].headers["x-trino-client-tags"] == f"rid:{rid}"
    msgs = {r.name: r.getMessage() for r in caplog.records if r.name in ("console.access", "console.trino")}
    assert msgs["console.trino"].startswith(f"rid={rid} trino_query_id=20261219_000000_00001_abcde ")
    assert msgs["console.access"].startswith(f"rid={rid} user=admin method=POST path=/api/v1/query status=200")


async def test_supervised_worker_has_no_request_id():
    import asyncio

    from console_api.core.loader import supervise
    from console_api.testing import make_ctx

    got: list[str | None] = []

    async def worker(ctx):
        got.append(current_request_id())

    set_request_id("leaky")  # e.g. a feature started while serving a request
    try:
        handle = supervise("t", worker, make_ctx())
        await asyncio.wait_for(handle.task, 2)
    finally:
        set_request_id(None)
    assert got == [None]


# ---------------------------------------------------------------------------- core_access_events capture
class _Db:
    def __init__(self) -> None:
        self.rows: list[tuple] = []

    async def execute(self, sql: str, *args):
        self.rows.append(args)
        return 1


def _guarded_app(db: _Db) -> FastAPI:
    from types import SimpleNamespace

    app = FastAPI()
    app.state.ctx = SimpleNamespace(db=db)

    @app.post("/api/v1/admin")
    async def admin():
        return JSONResponse({"detail": "admin only"}, status_code=403)

    @app.post("/api/v1/jobs")
    async def jobs(request: Request):
        if request.headers.get("x-ok"):
            return {"ok": True}
        return JSONResponse({"detail": "writes outside the team's grants"}, status_code=422)

    @app.post("/api/v1/bad")
    async def bad():
        return JSONResponse({"detail": "validation"}, status_code=422)

    @app.get("/api/v1/read")
    async def read():
        return {"ok": True}

    app.add_middleware(RequestIdMiddleware)
    return app


async def test_denials_and_follow_up_writes_are_recorded():
    db = _Db()
    async with _client(_guarded_app(db)) as c:
        h = {"X-Console-User": "ann"}
        await c.post("/api/v1/admin", headers=h)  # 403
        await c.post("/api/v1/jobs", headers=h)  # 422 from the write guard
        await c.post("/api/v1/bad", headers=h)  # a plain validation 422 is not a denial
        await c.get("/api/v1/read", headers=h)  # reads are never recorded
        await c.post("/api/v1/jobs", headers={**h, "x-ok": "1"})  # the retry that worked
        await c.post("/api/v1/jobs", headers={"X-Console-User": "zed", "x-ok": "1"})  # never denied: not recorded
    assert [(r[0], r[1], r[2], r[3], r[5]) for r in db.rows] == [
        ("ann", "POST", "/api/v1/admin", 403, True),
        ("ann", "POST", "/api/v1/jobs", 422, True),
        ("ann", "POST", "/api/v1/jobs", 200, False),
    ]


async def test_recording_failure_never_breaks_the_response():

    class Broken:
        async def execute(self, *a):
            raise RuntimeError("db down")

    from types import SimpleNamespace

    app = _guarded_app(_Db())
    app.state.ctx = SimpleNamespace(db=Broken())
    async with _client(app) as c:
        assert (await c.post("/api/v1/admin", headers={"X-Console-User": "ann"})).status_code == 403
