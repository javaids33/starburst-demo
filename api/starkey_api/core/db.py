"""Async Postgres access (psycopg 3 pool, dict rows, no ORM).

    rows = await ctx.db.fetch("SELECT * FROM jobs WHERE owner = %s", user)
    async with ctx.db.transaction() as tx:
        await tx.execute("INSERT INTO jobs_x (doc) VALUES (%s)", Jsonb({"a": 1}))

Placeholders are `%s`. Wrap dict/list values destined for jsonb columns with `Jsonb`.
Calls without args run with params=None, so a literal `%` in the SQL needs no escaping.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import asynccontextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row, tuple_row
from psycopg.types.json import Json, Jsonb
from psycopg_pool import AsyncConnectionPool

__all__ = ["Db", "Tx", "Json", "Jsonb", "public_schema_for"]

log = logging.getLogger("starkey.db")


def public_schema_for(schema: str) -> str:
    """Trino-facing schema paired with a feature schema ('starkey' -> 'starkey_public')."""
    return "starkey_public" if schema == "starkey" else f"{schema}_public"


def _params(args: Sequence[Any]) -> Sequence[Any] | None:
    return tuple(args) if args else None


class _Methods:
    """fetch/fetchrow/fetchval/execute/executemany over a single connection."""

    _conn: psycopg.AsyncConnection

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        async with self._conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql, _params(args))
            if cur.description is None:
                return []
            return list(await cur.fetchall())

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        async with self._conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql, _params(args))
            if cur.description is None:
                return None
            return await cur.fetchone()

    async def fetchval(self, sql: str, *args: Any) -> Any:
        async with self._conn.cursor(row_factory=tuple_row) as cur:
            await cur.execute(sql, _params(args))
            if cur.description is None:
                return None
            row = await cur.fetchone()
            return None if row is None else row[0]

    async def execute(self, sql: str, *args: Any) -> int:
        async with self._conn.cursor(row_factory=tuple_row) as cur:
            await cur.execute(sql, _params(args))
            return cur.rowcount

    async def executemany(self, sql: str, args_seq: Iterable[Sequence[Any]]) -> int:
        async with self._conn.cursor(row_factory=tuple_row) as cur:
            await cur.executemany(sql, [tuple(a) for a in args_seq])
            return cur.rowcount


class Tx(_Methods):
    """Methods bound to one connection inside a transaction (see Db.transaction)."""

    def __init__(self, conn: psycopg.AsyncConnection):
        self._conn = conn

    @property
    def conn(self) -> psycopg.AsyncConnection:
        return self._conn


class Db:
    """Pool wrapper. Every connection runs `SET search_path = <schema>, public`."""

    def __init__(
        self,
        url: str,
        *,
        schema: str = "starkey",
        min_size: int = 1,
        max_size: int = 10,
        public_schema: str | None = None,
    ):
        self.url = url
        self.schema = schema
        self.public_schema = public_schema or public_schema_for(schema)
        self.pool = AsyncConnectionPool(
            url,
            min_size=min_size,
            max_size=max_size,
            open=False,
            kwargs={"autocommit": True, "row_factory": dict_row},
            configure=self._configure,
        )

    async def _configure(self, conn: psycopg.AsyncConnection) -> None:
        await conn.execute(f'SET search_path = "{self.schema}", public')

    async def open(self, *, wait: bool = True, timeout: float = 30.0) -> None:
        await self.pool.open(wait=wait, timeout=timeout)

    async def close(self) -> None:
        await self.pool.close()

    async def wait_ready(self, timeout: float = 60.0) -> None:
        """Open the pool, retrying until Postgres accepts connections or `timeout` elapses."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        delay = 0.5
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(self.url, connect_timeout=5) as conn:
                    await conn.execute("SELECT 1")
                break
            except Exception as e:
                if loop.time() >= deadline:
                    raise
                log.warning("postgres not ready (%s); retrying in %.1fs", e, delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 5.0)
        await self.open(wait=True, timeout=max(5.0, deadline - loop.time()))

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[psycopg.AsyncConnection]:
        async with self.pool.connection() as conn:
            yield conn

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[Tx]:
        async with self.pool.connection() as conn:
            async with conn.transaction():
                yield Tx(conn)

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        async with self.pool.connection() as conn:
            return await Tx(conn).fetch(sql, *args)

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        async with self.pool.connection() as conn:
            return await Tx(conn).fetchrow(sql, *args)

    async def fetchval(self, sql: str, *args: Any) -> Any:
        async with self.pool.connection() as conn:
            return await Tx(conn).fetchval(sql, *args)

    async def execute(self, sql: str, *args: Any) -> int:
        async with self.pool.connection() as conn:
            return await Tx(conn).execute(sql, *args)

    async def executemany(self, sql: str, args_seq: Iterable[Sequence[Any]]) -> int:
        async with self.pool.connection() as conn:
            async with conn.transaction():
                return await Tx(conn).executemany(sql, args_seq)

    async def ping(self, timeout: float = 2.0) -> bool:
        try:
            return await asyncio.wait_for(self.fetchval("SELECT 1"), timeout) == 1
        except Exception:
            return False
