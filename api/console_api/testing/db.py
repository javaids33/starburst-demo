"""Test kit: FakeDb, pg_db (real Postgres in a throwaway schema), make_ctx, app_client, assert_run_finished_once.

    db = FakeDb().when(r"FROM jobs_jobs", [{"id": 1, "name": "a"}])
    ctx = make_ctx(db=db, admins="alice")

    async with app_client(["jobs"], db=db, user="alice") as client:
        r = await client.get("/api/v1/jobs")

    @pytest.mark.pg_features("jobs")
    async def test_x(pg_db): await pg_db.fetch("SELECT * FROM jobs_jobs")

pg_db needs CONSOLE_TEST_DATABASE_URL (e.g. postgresql://console:console@localhost:5433/console) and is skipped
otherwise. It creates schema test_<CONSOLE_TEST_TASK|local>_<rand> (+ <schema>_public), applies core migrations and
the marked features' migrations, and drops both schemas afterwards.
"""

from __future__ import annotations

import importlib
import logging
import os
import re
import secrets
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from contextlib import asynccontextmanager
from typing import Any

from ..core.bus import EventBus
from ..core.context import Ctx
from ..core.registry import Registry
from ..core.settings import Settings

TEST_DB_ENV = "CONSOLE_TEST_DATABASE_URL"
TEST_TASK_ENV = "CONSOLE_TEST_TASK"

Rows = list[dict[str, Any]]
RowsSpec = Sequence[dict[str, Any]] | Callable[[str, tuple[Any, ...]], Sequence[dict[str, Any]]]


# ---------------------------------------------------------------- FakeDb


class FakeDb:
    """Scripted stand-in for core.db.Db.

    `when(regex, rows)` answers matching SQL (re.search, case-insensitive, DOTALL); the most recently added
    matching rule wins. `rows` may be a list of dicts or `fn(sql, args) -> rows`. Unmatched queries return no
    rows (execute -> 0). Every call is recorded in `.executed` as (sql, args).
    """

    def __init__(self) -> None:
        self.rules: list[tuple[re.Pattern[str], RowsSpec | None, int | None, BaseException | None]] = []
        self.executed: list[tuple[str, tuple[Any, ...]]] = []
        self.schema = "console"
        self.public_schema = "console_public"

    def when(
        self,
        pattern: str,
        rows: RowsSpec | None = None,
        *,
        rowcount: int | None = None,
        error: BaseException | None = None,
    ) -> FakeDb:
        self.rules.append((re.compile(pattern, re.IGNORECASE | re.DOTALL), rows, rowcount, error))
        return self

    def reset(self) -> None:
        self.executed.clear()

    def calls(self, pattern: str | None = None) -> list[tuple[str, tuple[Any, ...]]]:
        if pattern is None:
            return list(self.executed)
        rx = re.compile(pattern, re.IGNORECASE | re.DOTALL)
        return [c for c in self.executed if rx.search(c[0])]

    def _answer(self, sql: str, args: tuple[Any, ...]) -> tuple[Rows, int | None]:
        self.executed.append((sql, args))
        for rx, rows, rowcount, error in reversed(self.rules):
            if rx.search(sql):
                if error is not None:
                    raise error
                if callable(rows):
                    out = list(rows(sql, args) or [])
                else:
                    out = [dict(r) for r in (rows or [])]
                return out, rowcount
        return [], None

    async def fetch(self, sql: str, *args: Any) -> Rows:
        return self._answer(sql, args)[0]

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        rows = self._answer(sql, args)[0]
        return rows[0] if rows else None

    async def fetchval(self, sql: str, *args: Any) -> Any:
        rows = self._answer(sql, args)[0]
        if not rows:
            return None
        first = rows[0]
        return next(iter(first.values()), None) if isinstance(first, dict) else first[0]

    async def execute(self, sql: str, *args: Any) -> int:
        rows, rowcount = self._answer(sql, args)
        return rowcount if rowcount is not None else len(rows)

    async def executemany(self, sql: str, args_seq: Iterable[Sequence[Any]]) -> int:
        total = 0
        for a in args_seq:
            rows, rowcount = self._answer(sql, tuple(a))
            total += rowcount if rowcount is not None else len(rows)
        return total

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[FakeDb]:
        yield self

    async def ping(self, timeout: float = 2.0) -> bool:
        return True

    async def close(self) -> None:
        return None


# ---------------------------------------------------------------- ctx


def _default_trino() -> Any:
    try:
        from .trino import FakeTrino  # type: ignore[import-not-found]  # api_trino
    except ImportError:
        return None
    return FakeTrino()


_CTX_FIELDS = {"db", "trino", "settings", "bus", "registry", "log"}


def make_ctx(**overrides: Any) -> Ctx:
    """Ctx with fakes: FakeDb, FakeTrino (when api_trino is present), recording EventBus, fresh Registry.

    Ctx fields (db, trino, settings, bus, registry, log) are taken from overrides; any other keyword is a
    Settings field override, e.g. make_ctx(admins="alice", auth_mode="session").
    """
    settings_kw = {k: v for k, v in overrides.items() if k not in _CTX_FIELDS}
    settings = overrides.get("settings")
    if settings is None:
        settings = Settings(**settings_kw)
    elif settings_kw:
        settings = settings.model_copy(update=settings_kw)
    return Ctx(
        db=overrides["db"] if "db" in overrides else FakeDb(),
        trino=overrides["trino"] if "trino" in overrides else _default_trino(),
        settings=settings,
        bus=overrides.get("bus") or EventBus(record=True),
        registry=overrides.get("registry") or Registry(),
        log=overrides.get("log") or logging.getLogger("console.test"),
    )


def assert_run_finished_once(bus: EventBus, run_id: Any) -> dict[str, Any]:
    """Assert exactly one run.finished for run_id was published (bus must record, as make_ctx's does)."""
    if not getattr(bus, "record", False):
        raise AssertionError("bus is not recording; build it with EventBus(record=True) (make_ctx does)")
    hits = [p for p in bus.published("run.finished") if p.get("run_id") == run_id]
    assert len(hits) == 1, f"expected exactly one run.finished for run_id={run_id!r}, got {len(hits)}: {hits}"
    return hits[0]


# ---------------------------------------------------------------- app client


@asynccontextmanager
async def app_client(
    feature_ids: Iterable[str] = (),
    *,
    user: str | None = None,
    headers: dict[str, str] | None = None,
    start_workers: bool = False,
    run_migrations: bool | None = None,
    package: str | None = None,
    **fakes: Any,
) -> AsyncIterator[Any]:
    """httpx.AsyncClient over ASGITransport for an app with only `feature_ids` loaded (lifespan run).

    fakes: `ctx=` a full Ctx, or Ctx fields / Settings overrides passed to make_ctx (db=FakeDb(), trino=...).
    The client exposes `.app` and `.ctx`. Workers are not started unless start_workers=True.
    """
    import httpx

    from ..core.loader import FEATURES_PACKAGE
    from ..main import create_app

    ctx = fakes.pop("ctx", None) or make_ctx(**fakes)
    app = create_app(
        ctx=ctx,
        features=list(feature_ids),
        package=package or FEATURES_PACKAGE,
        start_workers=start_workers,
        run_migrations=run_migrations,
        min_backoff=0.01,
        max_backoff=0.05,
    )
    hdrs = dict(headers or {})
    if user is not None:
        hdrs.setdefault("X-Console-User", user)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://console", headers=hdrs) as client:
            client.app = app  # type: ignore[attr-defined]
            client.ctx = ctx  # type: ignore[attr-defined]
            yield client


# ---------------------------------------------------------------- real Postgres


def _task_slug() -> str:
    task = os.environ.get(TEST_TASK_ENV, "local").lower()
    return re.sub(r"[^a-z0-9_]", "_", task)[:30] or "local"


async def drop_schemas(url: str, *schemas: str) -> None:
    import psycopg
    from psycopg import sql as psql

    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        for s in schemas:
            await conn.execute(psql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(psql.Identifier(s)))


@asynccontextmanager
async def temp_db(
    features: Iterable[str] = (),
    *,
    url: str | None = None,
    schema: str | None = None,
    run_core: bool = True,
    keep: bool = False,
) -> AsyncIterator[Any]:
    """A real core.db.Db on a throwaway schema with core + `features` migrations applied; dropped on exit."""
    from ..core import migrations
    from ..core.db import Db

    url = url or os.environ.get(TEST_DB_ENV)
    if not url:
        raise RuntimeError(f"{TEST_DB_ENV} is not set")
    schema = schema or f"test_{_task_slug()}_{secrets.token_hex(4)}"
    db = Db(url, schema=schema, min_size=1, max_size=4)
    await db.open(wait=True, timeout=15)
    try:
        if run_core:
            await migrations.run_core(db)
        for fid in features:
            mod = importlib.import_module(f"console_api.features.{fid}")
            feat = mod.FEATURE
            if feat.migrations_dir is not None:
                await migrations.apply_dir(db, fid, feat.migrations_dir)
        yield db
    finally:
        await db.close()
        if not keep:
            await drop_schemas(url, db.public_schema, db.schema)


def _marked_features(request: Any) -> list[str]:
    out: list[str] = []
    for m in request.node.iter_markers("pg_features"):
        for a in m.args:
            if isinstance(a, (list, tuple)):
                out.extend(a)
            else:
                out.append(a)
    seen: list[str] = []
    for f in out:
        if f not in seen:
            seen.append(f)
    return seen


try:  # pytest is a dev dependency; the fixture is only defined when it is installed
    import pytest
    import pytest_asyncio
except ImportError:  # pragma: no cover
    pass
else:

    @pytest_asyncio.fixture
    async def pg_db(request: Any) -> AsyncIterator[Any]:
        """Real Db on a throwaway schema (core + @pytest.mark.pg_features(...) migrations). Skips without a DB URL."""
        url = os.environ.get(TEST_DB_ENV)
        if not url:
            pytest.skip(f"{TEST_DB_ENV} not set")
        async with temp_db(_marked_features(request), url=url) as db:
            yield db

    @pytest.fixture
    def fake_db() -> FakeDb:
        return FakeDb()

    @pytest.fixture
    def fake_ctx(fake_db: FakeDb) -> Ctx:
        return make_ctx(db=fake_db)
