"""Watermark reader for query_events consumers (FROZEN contract).

    async with watermark.batch(ctx, "cost", limit=500) as rows:
        for r in rows: ...            # clean exit stores max(completed_seq); an exception stores nothing

Rows come from query_events_completed ordered by completed_seq. Consumers must stay idempotent.
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any


async def get(ctx: Any, consumer: str) -> int:
    v = await ctx.db.fetchval("SELECT value FROM core_watermarks WHERE consumer = %s", consumer)
    return int(v or 0)


async def reset(ctx: Any, consumer: str, value: int = 0) -> None:
    await ctx.db.execute(
        "INSERT INTO core_watermarks (consumer, value, updated_at) VALUES (%s, %s, now()) "
        "ON CONFLICT (consumer) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
        consumer,
        value,
    )


async def _advance(ctx: Any, consumer: str, value: int) -> None:
    await ctx.db.execute(
        "INSERT INTO core_watermarks (consumer, value, updated_at) VALUES (%s, %s, now()) "
        "ON CONFLICT (consumer) DO UPDATE SET value = GREATEST(core_watermarks.value, EXCLUDED.value), "
        "updated_at = now()",
        consumer,
        value,
    )


@asynccontextmanager
async def batch(
    ctx: Any,
    consumer: str,
    limit: int = 500,
    include_internal: bool = False,
    with_plans: bool = False,
) -> AsyncIterator[list[dict[str, Any]]]:
    mark = await get(ctx, consumer)
    where = "e.completed_seq > %s" + ("" if include_internal else " AND NOT e.internal")
    if with_plans:
        sql = (
            "SELECT e.*, p.plan, p.json_plan, p.operator_summaries FROM query_events_completed e "
            "LEFT JOIN query_event_plans p ON p.query_id = e.query_id "
            f"WHERE {where} ORDER BY e.completed_seq LIMIT %s"
        )
    else:
        sql = f"SELECT e.* FROM query_events_completed e WHERE {where} ORDER BY e.completed_seq LIMIT %s"
    rows = await ctx.db.fetch(sql, mark, limit)
    yield rows
    if rows:
        await _advance(ctx, consumer, max(int(r["completed_seq"]) for r in rows))
