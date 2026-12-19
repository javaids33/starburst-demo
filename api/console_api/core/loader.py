"""Feature loader: discover -> topo sort -> per feature: migrations, router, on_startup, workers.

1. Discover `console_api.features.*` (pkgutil), import, read FEATURE; skip CONSOLE_DISABLED_FEATURES.
2. Topologically sort by requires+optional (stable, alphabetical tiebreak). Members of a `requires` cycle are failed;
   `optional` edges that would close a cycle are dropped (they are only ordering hints).
   A feature whose `requires` entry is missing/failed/disabled is failed with `missing dependency: <id>`.
3. In order: migrations, include_router(prefix=/api/v1/<id>), on_startup(ctx), workers (supervised, restart with
   backoff 1s..60s). Any exception marks that feature failed; the app never crashes because of one feature.
"""

from __future__ import annotations

import asyncio
import heapq
import importlib
import logging
import pkgutil
import re
import time
import traceback
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request

from . import migrations
from .context import Ctx
from .feature import FEATURE_ID_RE, Feature
from .reqlog import set_request_id

log = logging.getLogger("console.loader")

FEATURES_PACKAGE = "console_api.features"
API_PREFIX = "/api/v1"


@dataclass
class FeatureState:
    id: str
    title: str
    status: str = "pending"  # pending -> ok | failed | disabled
    error: str | None = None
    requires: list[str] = field(default_factory=list)
    optional: list[str] = field(default_factory=list)
    feature: Feature | None = None
    module: str | None = None

    def fail(self, error: str) -> None:
        self.status = "failed"
        self.error = error

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "error": self.error,
            "requires": list(self.requires),
        }


# ---------------------------------------------------------------- discovery


def _short_error(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"


def discover(
    package: str = FEATURES_PACKAGE,
    *,
    only: Iterable[str] | None = None,
    disabled: Iterable[str] = (),
) -> dict[str, FeatureState]:
    """Import every feature package under `package`. Never raises for a broken feature."""
    states: dict[str, FeatureState] = {}
    only_set = set(only) if only is not None else None
    disabled_set = set(disabled)
    pkg = importlib.import_module(package)
    names = sorted(m.name for m in pkgutil.iter_modules(pkg.__path__) if m.ispkg and not m.name.startswith("_"))
    for name in names:
        if name == "tests" or (only_set is not None and name not in only_set):
            continue
        st = FeatureState(id=name, title=name, module=f"{package}.{name}")
        states[name] = st
        if name in disabled_set:
            st.status = "disabled"
            continue
        if not FEATURE_ID_RE.match(name):
            st.fail(f"invalid feature directory name {name!r}")
            continue
        try:
            mod = importlib.import_module(st.module)
            feat = getattr(mod, "FEATURE", None)
            if not isinstance(feat, Feature):
                raise TypeError(f"{st.module} does not define FEATURE = Feature(...)")
            if feat.id != name:
                raise ValueError(f"FEATURE.id {feat.id!r} != directory name {name!r}")
            st.feature = feat
            st.title = feat.title
            st.requires = list(feat.requires)
            st.optional = list(feat.optional)
        except Exception as e:
            log.error("feature %s failed to import:\n%s", name, traceback.format_exc())
            st.fail(f"import failed: {_short_error(e)}")
    if only_set:
        for missing in sorted(only_set - set(states)):
            log.warning("requested feature %s not found in %s", missing, package)
    return states


# ---------------------------------------------------------------- ordering


def _sccs(nodes: list[str], edges: dict[str, set[str]]) -> list[list[str]]:
    """Tarjan's strongly connected components (iterative)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    out: list[list[str]] = []
    counter = 0
    for root in nodes:
        if root in index:
            continue
        work: list[tuple[str, Iterable[str]]] = [(root, iter(sorted(edges.get(root, ()))))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter
                    counter += 1
                    stack.append(w)
                    on_stack.add(w)
                    work.append((w, iter(sorted(edges.get(w, ())))))
                    advanced = True
                    break
                if w in on_stack:
                    low[v] = min(low[v], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                out.append(sorted(comp))
    return out


def topo_order(states: dict[str, FeatureState]) -> list[str]:
    """Load order of loadable (pending) features. Marks cycle members failed in place.

    Dependencies (`d` before `f`) come from f.requires + f.optional restricted to loadable features;
    ties break alphabetically so the order is stable. Only cycles made of `requires` edges fail their members;
    `optional` edges inside a cycle of the combined graph are dropped, since they are soft ordering hints.
    """
    nodes = sorted(i for i, s in states.items() if s.status == "pending")
    node_set = set(nodes)
    req = {f: {d for d in states[f].requires if d in node_set and d != f} for f in nodes}
    self_loops = {f for f in nodes if f in states[f].requires}
    for comp in _sccs(nodes, req):
        if len(comp) > 1 or comp[0] in self_loops:
            cyc = " -> ".join([*comp, comp[0]])
            for f in comp:
                states[f].fail(f"dependency cycle: {cyc}")
    remaining = [f for f in nodes if states[f].status == "pending"]
    rem_set = set(remaining)
    full = {f: {d for d in (*states[f].requires, *states[f].optional) if d in rem_set and d != f} for f in remaining}
    comp_of = {f: i for i, comp in enumerate(_sccs(remaining, full)) for f in comp}
    # deps[f] = features f must come after (requires always; optional only when it does not close a cycle)
    deps = {f: {d for d in full[f] if d in req[f] or comp_of[d] != comp_of[f]} for f in remaining}
    indeg = {f: 0 for f in remaining}
    dependents: dict[str, list[str]] = {f: [] for f in remaining}
    for f in remaining:
        for d in deps[f]:
            if d in rem_set:
                indeg[f] += 1
                dependents[d].append(f)
    heap = [f for f in remaining if indeg[f] == 0]
    heapq.heapify(heap)
    order: list[str] = []
    while heap:
        f = heapq.heappop(heap)
        order.append(f)
        for g in dependents[f]:
            indeg[g] -= 1
            if indeg[g] == 0:
                heapq.heappush(heap, g)
    return order


# ---------------------------------------------------------------- workers


@dataclass
class WorkerHandle:
    name: str
    task: asyncio.Task[Any] | None = None
    restarts: int = 0
    last_error: str | None = None
    running: bool = False
    delays: list[float] = field(default_factory=list)  # backoff delays used before each restart


def supervise(
    name: str,
    fn: Callable[[Ctx], Awaitable[Any]],
    ctx: Ctx,
    *,
    min_backoff: float = 1.0,
    max_backoff: float = 60.0,
) -> WorkerHandle:
    """Run `await fn(ctx)` in a task; on exception log the traceback and restart with exponential backoff.

    A worker that returns normally is not restarted. Backoff resets after a run longer than max_backoff.
    """
    handle = WorkerHandle(name)

    async def runner() -> None:
        set_request_id(None)  # workers are never part of a request: their Trino lines say rid=-
        backoff = min_backoff
        while True:
            started = time.monotonic()
            handle.running = True
            try:
                await fn(ctx)
                log.info("worker %s returned; not restarting", name)
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:
                handle.last_error = _short_error(e)
                if time.monotonic() - started > max_backoff:
                    backoff = min_backoff  # it ran fine for a while: start over
                log.error("worker %s crashed; restarting in %.2fs\n%s", name, backoff, traceback.format_exc())
            finally:
                handle.running = False
            handle.delays.append(backoff)
            await asyncio.sleep(backoff)
            handle.restarts += 1
            backoff = min(backoff * 2, max_backoff)

    handle.task = asyncio.create_task(runner(), name=f"worker:{name}")
    return handle


# ---------------------------------------------------------------- loading


def _feature_guard(feature_id: str) -> Callable[[Request], Awaitable[None]]:
    async def guard(request: Request) -> None:
        states = getattr(request.app.state, "features", {}) or {}
        st = states.get(feature_id)
        if st is not None and st.status != "ok":
            raise HTTPException(503, f"feature {feature_id} is {st.status}: {st.error or ''}".strip())

    return guard


def _uses_real_db(db: Any) -> bool:
    from .db import Db

    return isinstance(db, Db)


async def load_features(
    app: FastAPI,
    ctx: Ctx,
    *,
    package: str = FEATURES_PACKAGE,
    only: Iterable[str] | None = None,
    run_migrations: bool | None = None,
    start_workers: bool = True,
    min_backoff: float = 1.0,
    max_backoff: float = 60.0,
) -> dict[str, FeatureState]:
    """Discover, order and start features. Results are stored on app.state.features (id -> FeatureState)."""
    if run_migrations is None:
        run_migrations = _uses_real_db(ctx.db)
    states = discover(package, only=only, disabled=ctx.settings.disabled_features_list)
    app.state.features = states
    handles: list[WorkerHandle] = getattr(app.state, "worker_handles", None) or []
    app.state.worker_handles = handles

    for fid in topo_order(states):
        st = states[fid]
        feat = st.feature
        assert feat is not None
        missing = [r for r in st.requires if r not in states or states[r].status != "ok"]
        if missing:
            st.fail(f"missing dependency: {missing[0]}")
            log.error("feature %s not loaded: %s", fid, st.error)
            continue
        fctx = ctx.for_feature(fid)
        stage = "migrations"
        try:
            if run_migrations and feat.migrations_dir is not None:
                await migrations.apply_dir(ctx.db, fid, feat.migrations_dir)
            stage = "router"
            if feat.router is not None:
                app.include_router(
                    feat.router,
                    prefix=f"{API_PREFIX}/{fid}",
                    tags=[fid],
                    dependencies=[Depends(_feature_guard(fid))],
                )
            stage = "on_startup"
            st.status = "ok"  # requirers loaded later see us as ok; reverted below on failure
            if feat.on_startup is not None:
                await feat.on_startup(fctx)
        except Exception as e:
            log.error("feature %s failed during %s:\n%s", fid, stage, traceback.format_exc())
            st.fail(f"{stage} failed: {_short_error(e)}")
            continue
        if start_workers:
            for i, w in enumerate(feat.workers):
                wname = f"{fid}.{getattr(w, '__name__', f'worker{i}')}"
                handles.append(supervise(wname, w, fctx, min_backoff=min_backoff, max_backoff=max_backoff))
        log.info("feature %s loaded", fid)

    ok = sorted(i for i, s in states.items() if s.status == "ok")
    failed = sorted(i for i, s in states.items() if s.status == "failed")
    log.info("features: %d ok, %d failed %s", len(ok), len(failed), failed or "")
    return states


async def stop_workers(app: FastAPI) -> None:
    handles: list[WorkerHandle] = getattr(app.state, "worker_handles", None) or []
    tasks = [h.task for h in handles if h.task is not None]
    for t in tasks:
        t.cancel()
    for t in tasks:
        try:
            await t
        except (asyncio.CancelledError, Exception):
            pass
    handles.clear()


# ---------------------------------------------------------------- root aliases

_ROOT_RE = re.compile(r"^/api/v1/[^/]+/?$")


class _RootAliasMiddleware:
    """Serve root routes for both `/api/v1/x` and `/api/v1/x/` without a 307 (redirect_slashes=False).

    When the requested form has no route but the other form does, the request is routed to the other form.
    Routes are checked at request time, so routers included after startup (features) are covered.
    """

    def __init__(self, app: Any, fastapi_app: FastAPI):
        self.app = app
        self.fastapi_app = fastapi_app

    def _has_route(self, scope: dict[str, Any]) -> bool:
        from starlette.routing import Match

        for route in self.fastapi_app.router.routes:
            try:
                match, _ = route.matches(scope)
            except Exception:  # pragma: no cover - defensive against exotic routes
                continue
            if match in (Match.FULL, Match.PARTIAL):
                return True
        return False

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            path = scope.get("path", "")
            if _ROOT_RE.match(path) and not self._has_route(scope):
                alt = path[:-1] if path.endswith("/") else path + "/"
                alt_scope = dict(scope, path=alt, raw_path=alt.encode())
                if self._has_route(alt_scope):
                    scope = alt_scope
        await self.app(scope, receive, send)


def add_root_aliases(app: FastAPI) -> None:
    """Install root-route aliasing (idempotent). Must be called before the app starts serving."""
    if getattr(app.state, "root_aliases", False):
        return
    app.state.root_aliases = True
    app.add_middleware(_RootAliasMiddleware, fastapi_app=app)
