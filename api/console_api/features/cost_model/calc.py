"""Pure cost formulas (the single implementation used by the worker, recompute, /internal and cost_for)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

GIB_HOUR = 1024**3 * 3600


def _f(v: Any) -> float:
    try:
        return float(v) if v is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def pick_pricing(pricing: list[dict[str, Any]], at: datetime | None) -> dict[str, Any] | None:
    """Latest pricing row with effective_from <= at (ties: higher id). Falls back to the earliest row."""
    if not pricing:
        return None
    rows = sorted(pricing, key=lambda p: (p["effective_from"], p.get("id") or 0))
    if at is None:
        return rows[-1]
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    chosen = rows[0]
    for p in rows:
        if p["effective_from"] <= at:
            chosen = p
    return chosen


def compute_cost(ev: dict[str, Any], p: dict[str, Any]) -> dict[str, float]:
    """Allocated cost of one completed query under pricing row `p`."""
    cpu_s = max(0.0, _f(ev.get("cpu_s")))
    wall_s = max(0.0, _f(ev.get("wall_s")))
    scan = _f(ev.get("physical_input_bytes")) / 1e12 * _f(p["scan_tb_usd"])
    if p.get("model") == "node_hour":
        vcpus = max(1, int(p.get("vcpus_per_node") or 1))
        util = max(0.05, min(1.0, cpu_s / (wall_s * vcpus))) if wall_s > 0 else 0.05
        cpu = wall_s / 3600 * _f(p["node_hour_usd"]) * util
        mem = 0.0
    else:
        cpu = cpu_s / 3600 * _f(p["vcpu_hour_usd"])
        cum = ev.get("cumulative_memory")
        if cum is None:
            cum = _f(ev.get("peak_user_memory_bytes")) * wall_s
        mem = _f(cum) / GIB_HOUR * _f(p["mem_gb_hour_usd"])
    return {
        "cost_cpu_usd": cpu,
        "cost_mem_usd": mem,
        "cost_scan_usd": scan,
        "cost_total_usd": cpu + mem + scan,
    }


def cluster_cost(p: dict[str, Any] | None, hours: float) -> float:
    if not p:
        return 0.0
    return int(p["cluster_nodes"]) * _f(p["node_hour_usd"]) * max(0.0, hours)
