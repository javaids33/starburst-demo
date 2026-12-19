"""Fixtures for api_events tests.

`ev_db` gives a throwaway Postgres schema with migration 010 applied (skips when Postgres is
unreachable). It uses a minimal Db shim with the frozen api_core interface so these tests do not
depend on api_core being merged.
"""
from __future__ import annotations

import asyncio
import os
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
import pytest_asyncio
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

API_DIR = Path(__file__).resolve().parents[1]
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

if sys.platform == "win32":  # psycopg async cannot use the Proactor loop
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

DSN = os.environ.get("STARKEY_TEST_DATABASE_URL", "postgresql://starkey:starkey@localhost:5433/starkey")
MIGRATION = API_DIR / "starkey_api" / "core" / "migrations" / "010_query_events.sql"


class _Conn:
    def __init__(self, conn: Any) -> None:
        self._c = conn

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        cur = await self._c.execute(sql, args or None)
        return await cur.fetchall() if cur.description else []

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        cur = await self._c.execute(sql, args or None)
        return await cur.fetchone() if cur.description else None

    async def fetchval(self, sql: str, *args: Any) -> Any:
        row = await self.fetchrow(sql, *args)
        return next(iter(row.values())) if row else None

    async def execute(self, sql: str, *args: Any) -> int:
        cur = await self._c.execute(sql, args or None)
        return cur.rowcount


class TestDb:
    __test__ = False

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self.pool = pool

    @asynccontextmanager
    async def transaction(self):
        async with self.pool.connection() as conn:
            async with conn.transaction():
                yield _Conn(conn)

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        async with self.pool.connection() as c:
            return await _Conn(c).fetch(sql, *args)

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        async with self.pool.connection() as c:
            return await _Conn(c).fetchrow(sql, *args)

    async def fetchval(self, sql: str, *args: Any) -> Any:
        async with self.pool.connection() as c:
            return await _Conn(c).fetchval(sql, *args)

    async def execute(self, sql: str, *args: Any) -> int:
        async with self.pool.connection() as c:
            return await _Conn(c).execute(sql, *args)


class RecordingBus:
    def __init__(self) -> None:
        self.published: list[tuple[str, dict[str, Any]]] = []

    def publish(self, topic: str, payload: dict[str, Any]) -> None:
        self.published.append((topic, payload))


def make_settings(**kw: Any) -> SimpleNamespace:
    base = dict(
        env="dev", env_map="starkey_dev=dev,starkey_prod=prod", ingest_drop_sources="starkey-healthcheck",
        internal_sources="starkey-internal,starkey-healthcheck", store_plans=True,
        store_plans_min_wall_s=0.0, event_retention_days=30,
    )
    base.update(kw)
    return SimpleNamespace(**base)


@pytest_asyncio.fixture
async def ev_db():
    schema = f"test_api_events_{uuid.uuid4().hex[:8]}"
    try:
        async with await psycopg.AsyncConnection.connect(DSN, autocommit=True, connect_timeout=3) as c:
            await c.execute(f"CREATE SCHEMA {schema}")
    except Exception as e:  # pragma: no cover
        pytest.skip(f"postgres unavailable: {e}")
    pool = AsyncConnectionPool(
        DSN, min_size=1, max_size=8, open=False, kwargs={"row_factory": dict_row, "autocommit": True,
                                                         "options": f"-c search_path={schema},public"},
    )
    await pool.open()
    db = TestDb(pool)
    await db.execute(MIGRATION.read_text(encoding="utf-8"))
    try:
        yield db
    finally:
        await pool.close()
        async with await psycopg.AsyncConnection.connect(DSN, autocommit=True) as c:
            await c.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture
def ctx_factory(ev_db):
    def make(**settings: Any) -> SimpleNamespace:
        return SimpleNamespace(db=ev_db, settings=make_settings(**settings), bus=RecordingBus())

    return make


@pytest.fixture
def ctx(ctx_factory):
    return ctx_factory()
