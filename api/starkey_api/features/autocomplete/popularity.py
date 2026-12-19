"""Usage-derived popularity (reads from the usage feature's views/tables; empty when absent)."""

from __future__ import annotations

from typing import Any

from .metadata import TTL_S as _TTL
from .metadata import USAGE_CACHE


async def _fetch(ctx: Any, sql: str, *args: Any) -> list[dict[str, Any]]:
    try:
        return await ctx.db.fetch(sql, *args)
    except Exception as e:  # usage feature missing/failed or DB hiccup: rank without it
        ctx.log.debug("autocomplete usage lookup failed: %s", e)
        return []


async def table_reads(ctx: Any) -> dict[str, int]:
    async def load() -> dict[str, int]:
        rows = await _fetch(ctx, "SELECT fqn, reads_30d FROM usage_popularity")
        return {str(r["fqn"]): int(r["reads_30d"] or 0) for r in rows}

    return await USAGE_CACHE.get_or_load(("tables",), _TTL, load)


async def user_tables_7d(ctx: Any, user: str) -> set[str]:
    async def load() -> set[str]:
        rows = await _fetch(
            ctx,
            "SELECT DISTINCT fqn FROM usage_table_daily WHERE user_name = %s AND day >= current_date - 7",
            user,
        )
        return {str(r["fqn"]) for r in rows}

    return await USAGE_CACHE.get_or_load(("user_tables", user), _TTL, load)


async def column_reads(ctx: Any, table_fqn: str) -> dict[str, int]:
    async def load() -> dict[str, int]:
        rows = await _fetch(
            ctx,
            "SELECT column_name, sum(queries)::bigint AS reads FROM usage_column_daily "
            "WHERE fqn = %s AND day >= current_date - 30 GROUP BY column_name",
            table_fqn,
        )
        return {str(r["column_name"]).lower(): int(r["reads"] or 0) for r in rows}

    return await USAGE_CACHE.get_or_load(("cols", table_fqn), _TTL, load)


async def user_columns_7d(ctx: Any, user: str, table_fqn: str) -> set[str]:
    async def load() -> set[str]:
        rows = await _fetch(
            ctx,
            "SELECT DISTINCT column_name FROM usage_column_daily "
            "WHERE fqn = %s AND user_name = %s AND day >= current_date - 7",
            table_fqn,
            user,
        )
        return {str(r["column_name"]).lower() for r in rows}

    return await USAGE_CACHE.get_or_load(("user_cols", user, table_fqn), _TTL, load)
