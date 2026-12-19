"""TTL cache over Trino metadata (catalogs, schemas, tables, columns, functions)."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

from console_api.core.sqlsafe import sql_literal, validate_ident
from console_api.core.tags import console_tags

SOURCE = "console-internal"
TTL_S = 60.0
FUNCTIONS_TTL_S = 3600.0


class TtlCache:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._d: dict[Any, tuple[float, Any]] = {}
        self._clock = clock

    def get(self, key: Any) -> Any | None:
        hit = self._d.get(key)
        if hit and hit[0] > self._clock():
            return hit[1]
        return None

    def put(self, key: Any, value: Any, ttl: float) -> None:
        self._d[key] = (self._clock() + ttl, value)

    def clear(self) -> None:
        self._d.clear()

    async def get_or_load(self, key: Any, ttl: float, loader: Callable[[], Awaitable[Any]]) -> Any:
        v = self.get(key)
        if v is None:
            v = await loader()
            self.put(key, v, ttl)
        return v


CACHE = TtlCache()  # Trino metadata
USAGE_CACHE = TtlCache()  # usage-derived popularity


async def _rows(ctx: Any, sql: str, catalog: str | None = None) -> list[list[Any]]:
    res = await ctx.trino.execute(
        sql, source=SOURCE, catalog=catalog, client_tags=console_tags("autocomplete"), max_rows=5000, timeout_s=10
    )
    if res.error:
        ctx.log.debug("autocomplete metadata query failed: %s", getattr(res.error, "message", res.error))
        return []
    return res.rows


def _safe(name: str) -> str | None:
    try:
        return validate_ident(name)
    except ValueError:
        return None


async def catalogs(ctx: Any) -> list[str]:
    async def load() -> list[str]:
        rows = await _rows(ctx, "SELECT catalog_name FROM system.metadata.catalogs ORDER BY 1")
        return [str(r[0]) for r in rows]

    return await CACHE.get_or_load(("catalogs",), TTL_S, load)


async def schemas(ctx: Any, catalog: str) -> list[str]:
    cat = _safe(catalog)
    if not cat:
        return []

    async def load() -> list[str]:
        rows = await _rows(ctx, f'SELECT schema_name FROM "{cat}".information_schema.schemata ORDER BY 1')
        return [str(r[0]) for r in rows]

    return await CACHE.get_or_load(("schemas", cat.lower()), TTL_S, load)


async def tables(ctx: Any, catalog: str, schema: str) -> list[tuple[str, str]]:
    """[(table_name, 'table'|'view')]"""
    cat = _safe(catalog)
    if not cat:
        return []

    async def load() -> list[tuple[str, str]]:
        rows = await _rows(
            ctx,
            f'SELECT table_name, table_type FROM "{cat}".information_schema.tables '
            f"WHERE table_schema = {sql_literal(schema)} ORDER BY 1",
        )
        return [(str(r[0]), "view" if "VIEW" in str(r[1] or "").upper() else "table") for r in rows]

    return await CACHE.get_or_load(("tables", cat.lower(), schema.lower()), TTL_S, load)


async def columns(ctx: Any, catalog: str, schema: str, table: str) -> list[tuple[str, str]]:
    """[(column_name, data_type)]"""
    cat = _safe(catalog)
    if not cat:
        return []

    async def load() -> list[tuple[str, str]]:
        rows = await _rows(
            ctx,
            f'SELECT column_name, data_type FROM "{cat}".information_schema.columns '
            f"WHERE table_schema = {sql_literal(schema)} AND table_name = {sql_literal(table)} "
            "ORDER BY ordinal_position",
        )
        return [(str(r[0]), str(r[1])) for r in rows]

    return await CACHE.get_or_load(("columns", cat.lower(), schema.lower(), table.lower()), TTL_S, load)


async def functions(ctx: Any) -> list[tuple[str, str]]:
    """[(name, return_type)] distinct by name."""

    async def load() -> list[tuple[str, str]]:
        rows = await _rows(ctx, "SHOW FUNCTIONS")
        seen: dict[str, str] = {}
        for r in rows:
            name = str(r[0])
            seen.setdefault(name, str(r[1]) if len(r) > 1 else "")
        return sorted(seen.items())

    return await CACHE.get_or_load(("functions",), FUNCTIONS_TTL_S, load)
