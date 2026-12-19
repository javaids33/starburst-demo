"""DB access shared by worker, router and service."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from .calc import compute_cost, pick_pricing

UPSERT = (
    "INSERT INTO cost_model_query (query_id, end_time, user_name, source, fingerprint, catalogs, resource_group, "
    "cost_cpu_usd, cost_mem_usd, cost_scan_usd, cost_total_usd, pricing_id, computed_at) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now()) "
    "ON CONFLICT (query_id) DO UPDATE SET end_time = EXCLUDED.end_time, user_name = EXCLUDED.user_name, "
    "source = EXCLUDED.source, fingerprint = EXCLUDED.fingerprint, catalogs = EXCLUDED.catalogs, "
    "resource_group = EXCLUDED.resource_group, cost_cpu_usd = EXCLUDED.cost_cpu_usd, "
    "cost_mem_usd = EXCLUDED.cost_mem_usd, cost_scan_usd = EXCLUDED.cost_scan_usd, "
    "cost_total_usd = EXCLUDED.cost_total_usd, pricing_id = EXCLUDED.pricing_id, computed_at = now()"
)

EVENT_COLS = (
    "query_id, end_time, user_name, source, fingerprint, catalogs, resource_group, cpu_s, wall_s, "
    "physical_input_bytes, cumulative_memory, peak_user_memory_bytes"
)


async def load_pricing(db: Any) -> list[dict[str, Any]]:
    return await db.fetch("SELECT * FROM cost_model_pricing ORDER BY effective_from, id")


def cost_row(ev: dict[str, Any], pricing: list[dict[str, Any]]) -> tuple[Any, ...] | None:
    end = ev.get("end_time") or datetime.now(UTC)
    p = pick_pricing(pricing, end)
    if p is None:
        return None
    c = compute_cost(ev, p)
    return (
        ev["query_id"], ev.get("end_time"), ev.get("user_name"), ev.get("source"), ev.get("fingerprint"),
        list(ev.get("catalogs") or []), ev.get("resource_group"),
        c["cost_cpu_usd"], c["cost_mem_usd"], c["cost_scan_usd"], c["cost_total_usd"], p.get("id"),
    )  # fmt: skip


async def upsert_events(db: Any, events: list[dict[str, Any]], pricing: list[dict[str, Any]] | None = None) -> int:
    pricing = pricing if pricing is not None else await load_pricing(db)
    rows = [r for r in (cost_row(e, pricing) for e in events) if r is not None]
    if rows:
        await db.executemany(UPSERT, rows)
    return len(rows)
