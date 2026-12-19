"""Trino Console control plane ASGI app.

Startup: settings -> Postgres (wait) -> ensure_trino_reader -> core migrations (abort on failure) -> ctx ->
core routers (core_api, then api_trino's query_api and api_events' events if present) -> core WORKERS ->
feature loader. Run with a SINGLE uvicorn process (the completed_seq writer requires it):

    uvicorn console_api.main:app --host 0.0.0.0 --port 8700 --workers 1
"""

from __future__ import annotations

import asyncio
import functools
import importlib
import logging
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse

from . import __version__
from .core import core_api, migrations
from .core.context import Ctx, create_ctx
from .core.db import Db
from .core.loader import FEATURES_PACKAGE, WorkerHandle, add_root_aliases, load_features, stop_workers, supervise
from .core.reqlog import RequestIdMiddleware
from .core.settings import Settings, get_settings

log = logging.getLogger("console.main")

# Sibling core modules (wave 0 runs api_core, api_trino and api_events in parallel): imported defensively.
OPTIONAL_CORE_ROUTERS = ("console_api.core.query_api", "console_api.core.events")
OPTIONAL_CORE_WORKERS = ("console_api.core.events",)
EVENTS_PATH = "/api/v1/events/trino"
MB = 1024 * 1024


def _setup_logging() -> None:
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@functools.cache
def _import_optional(modname: str) -> Any | None:
    try:
        return importlib.import_module(modname)
    except ModuleNotFoundError as e:
        if e.name == modname:
            log.warning("optional core module %s not present; skipping", modname)
        else:
            log.exception("optional core module %s failed to import; skipping", modname)
        return None
    except Exception:
        log.exception("optional core module %s failed to import; skipping", modname)
        return None


def core_workers() -> list[Callable[[Ctx], Awaitable[Any]]]:
    out: list[Callable[[Ctx], Awaitable[Any]]] = []
    for modname in OPTIONAL_CORE_WORKERS:
        mod = _import_optional(modname)
        if mod is not None:
            out.extend(getattr(mod, "WORKERS", None) or [])
    return out


class BodyLimitMiddleware:
    """Reject request bodies over a per-path-prefix limit with 413 (Content-Length check + streaming count)."""

    def __init__(self, app: Any, limits: Iterable[tuple[str, int]] = (), default: int | None = None):
        self.app = app
        self.limits = sorted(limits, key=lambda kv: -len(kv[0]))
        self.default = default

    def _limit_for(self, path: str) -> int | None:
        for prefix, limit in self.limits:
            if path.startswith(prefix):
                return limit
        return self.default

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self._limit_for(scope.get("path", ""))
        if limit is None:
            await self.app(scope, receive, send)
            return
        for k, v in scope.get("headers", ()):
            if k == b"content-length":
                try:
                    too_big = int(v) > limit
                except ValueError:
                    too_big = False
                if too_big:
                    resp = JSONResponse({"detail": f"request body exceeds {limit} bytes"}, status_code=413)
                    await resp(scope, receive, send)
                    return
        seen = 0

        async def limited_receive() -> dict[str, Any]:
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > limit:
                    raise StarletteHTTPException(413, f"request body exceeds {limit} bytes")
            return msg

        await self.app(scope, limited_receive, send)


def create_app(
    *,
    ctx: Ctx | None = None,
    settings: Settings | None = None,
    features: Iterable[str] | None = None,
    package: str = FEATURES_PACKAGE,
    load_features_on_startup: bool = True,
    start_workers: bool = True,
    run_migrations: bool | None = None,
    min_backoff: float = 1.0,
    max_backoff: float = 60.0,
) -> FastAPI:
    """Build the app. With `ctx=None` the lifespan opens Postgres from settings; tests pass their own ctx.

    features: restrict the loader to these feature ids (None = all). run_migrations: None = only with a real Db.
    """
    _setup_logging()
    only = list(features) if features is not None else None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned_db: Db | None = None
        the_ctx = ctx
        if the_ctx is None:
            s = settings or get_settings()
            owned_db = Db(s.database_url, schema=s.db_schema, min_size=s.db_pool_min, max_size=s.db_pool_max)
            await owned_db.wait_ready(timeout=s.db_connect_timeout_s)
            try:
                await migrations.ensure_trino_reader(owned_db, s)
            except Exception:
                log.exception("ensure_trino_reader failed (Trino postgres catalog may not work)")
            await migrations.run_core(owned_db)  # failure aborts startup
            the_ctx = create_ctx(db=owned_db, settings=s)
        elif run_migrations is not False and isinstance(the_ctx.db, Db):
            await migrations.run_core(the_ctx.db)
        app.state.ctx = the_ctx
        app.state.trino_status_cache = None
        await the_ctx.bus.start()
        handles: list[WorkerHandle] = app.state.worker_handles
        if start_workers:
            for w in core_workers():
                handles.append(
                    supervise(
                        f"core.{getattr(w, '__name__', 'worker')}",
                        w,
                        the_ctx.for_feature("core"),
                        min_backoff=min_backoff,
                        max_backoff=max_backoff,
                    )
                )
        if load_features_on_startup:
            await load_features(
                app,
                the_ctx,
                package=package,
                only=only,
                run_migrations=run_migrations,
                start_workers=start_workers,
                min_backoff=min_backoff,
                max_backoff=max_backoff,
            )
        try:
            yield
        finally:
            await stop_workers(app)
            await the_ctx.bus.stop()
            if owned_db is not None:
                trino = the_ctx.trino
                closer = getattr(trino, "aclose", None) or getattr(trino, "close", None)
                if closer is not None:
                    try:
                        res = closer()
                        if asyncio.iscoroutine(res):
                            await res
                    except Exception:
                        log.debug("trino client close failed", exc_info=True)
                await owned_db.close()

    app = FastAPI(title="Trino Console API", version=__version__, redirect_slashes=False, lifespan=lifespan)
    app.state.features = {}
    app.state.worker_handles = []
    app.state.ctx = None

    s = settings or (ctx.settings if ctx is not None else get_settings())
    app.add_middleware(
        BodyLimitMiddleware,
        limits=[(EVENTS_PATH, s.events_max_body_mb * MB)],
        default=s.max_body_mb * MB,
    )
    app.add_middleware(RequestIdMiddleware)  # added last = outermost: ids and access-logs 413s too
    add_root_aliases(app)

    app.include_router(core_api.router)
    for modname in OPTIONAL_CORE_ROUTERS:
        mod = _import_optional(modname)
        mount = getattr(mod, "mount", None) if mod is not None else None
        if callable(mount):  # module mounts its own routers (events: /events + /query_events)
            mount(app)
            continue
        router = getattr(mod, "router", None) if mod is not None else None
        if router is None:
            continue
        prefix = "" if str(getattr(router, "prefix", "")).startswith("/api/v1") else "/api/v1"
        app.include_router(router, prefix=prefix)
    return app


app = create_app()


def run() -> None:  # pragma: no cover - dev entry point
    import uvicorn

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # psycopg async needs selector
    uvicorn.run("console_api.main:app", host="0.0.0.0", port=8700, workers=1)


if __name__ == "__main__":  # pragma: no cover
    run()
