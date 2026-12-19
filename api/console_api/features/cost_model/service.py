"""Registry service 'cost_model': cost_for(query_id)."""

from __future__ import annotations

from typing import Any

from .store import EVENT_COLS, cost_row, load_pricing

COLS = [
    "query_id", "end_time", "user_name", "source", "fingerprint", "catalogs", "resource_group",
    "cost_cpu_usd", "cost_mem_usd", "cost_scan_usd", "cost_total_usd", "pricing_id",
]  # fmt: skip


class CostService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    async def cost_for(self, query_id: str) -> dict[str, Any] | None:
        db = self.ctx.db
        row = await db.fetchrow("SELECT * FROM cost_model_query_v WHERE query_id = %s", query_id)
        if row:
            return row
        ev = await db.fetchrow(
            f"SELECT {EVENT_COLS} FROM query_events WHERE query_id = %s AND end_time IS NOT NULL", query_id
        )
        if not ev:
            return None
        r = cost_row(ev, await load_pricing(db))
        return dict(zip(COLS, r, strict=True)) if r else None
