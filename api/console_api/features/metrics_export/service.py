"""Collects the exported families from the registry service and the query_events / incidents tables.

Reads only: cluster_overview through its registry service (latest_sample), query_events (the core table, read
with the internal-row filter used by every consumer) and the documented incidents_open view. Output carries
aggregates only (counts, quantiles, ratios): no query text, user names or ids leave through this endpoint.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from .exposition import Family

log = logging.getLogger("console.metrics_export")

FEATURE_ID = "metrics_export"
WINDOW_MINUTES = 5
STALE_SAMPLE_S = 120  # the cluster sampler ticks every 15s; older than this means the sampler is not running
TERMINAL_STATES = ("finished", "failed")


def _as_utc(ts: Any) -> datetime | None:
    if not isinstance(ts, datetime):
        return None
    return ts if ts.tzinfo is not None else ts.replace(tzinfo=UTC)


def cluster_families(sample: dict[str, Any] | None, now: datetime | None = None) -> list[Family]:
    """Families from the latest cluster_overview sample.

    up is 0 when there is no sample, the sample reports Trino down, or the sample is stale.
    """
    now = now or datetime.now(UTC)
    up = Family("console_trino_up", "1 when the latest Trino cluster sample is recent and reports Trino up, else 0.")
    queries = Family("console_trino_queries", "Trino queries by state, from the latest cluster sample.")
    nodes = Family("console_trino_active_nodes", "Trino nodes in the active state, from the latest cluster sample.")
    heap = Family("console_trino_heap_used_bytes", "Trino coordinator heap used, from the latest cluster sample.")

    fresh = False
    if sample is not None:
        ts = _as_utc(sample.get("ts"))
        fresh = ts is None or (now - ts).total_seconds() <= STALE_SAMPLE_S
        fresh = fresh and bool(sample.get("up"))
    up.add(1 if fresh else 0)

    if sample is not None:
        queries.add(sample.get("running"), state="running")
        queries.add(sample.get("queued"), state="queued")
        queries.add(sample.get("blocked"), state="blocked")
        nodes.add(sample.get("active_nodes"))
        heap.add(sample.get("heap_used_bytes"))
    return [up, queries, nodes, heap]


def query_families(
    state_counts: dict[str, int],
    wall: dict[str, Any] | None,
    window_minutes: int = WINDOW_MINUTES,
) -> list[Family]:
    """Families from query_events over the trailing window.

    state_counts maps lowercased state to count. wall holds {p95, n, total} over completed rows with wall_s, or
    None when the window has none. The wall family is a summary: quantile 0.95 plus _sum and _count.
    """
    per_state = Family(
        "console_query_events_total",
        f"User query events in the trailing {window_minutes} minutes by state (a windowed gauge, not a counter).",
    )
    for state in sorted(state_counts):
        per_state.add(state_counts[state], state=state)

    wall_fam = Family(
        "console_query_wall_seconds",
        f"Wall-clock seconds of user queries completed in the trailing {window_minutes} minutes.",
        type="summary",
    )
    if wall and wall.get("n"):
        p95 = wall.get("p95")
        wall_fam.add(float(p95) if p95 is not None else None, quantile="0.95")
        wall_fam.add_part("_sum", float(wall.get("total") or 0.0))
        wall_fam.add_part("_count", int(wall["n"]))

    done = sum(state_counts.get(s, 0) for s in TERMINAL_STATES)
    failed = state_counts.get("failed", 0)
    ratio = Family(
        "console_query_failure_ratio",
        f"Failed over finished-or-failed user queries in the trailing {window_minutes} minutes (0 when none).",
    )
    ratio.add(failed / done if done else 0.0)
    return [per_state, wall_fam, ratio]


async def _cluster(ctx: Any) -> list[Family]:
    svc = ctx.registry.get("service", "cluster_overview")
    sample = None
    if svc is not None:
        try:
            sample = await svc.latest_sample()
        except Exception:
            log.exception("cluster_overview.latest_sample failed; exporting trino_up 0")
    return cluster_families(sample)


async def _queries(ctx: Any) -> list[Family]:
    rows = await ctx.db.fetch(
        "SELECT lower(state) AS state, count(*) AS n FROM query_events "
        "WHERE NOT internal AND COALESCE(end_time, create_time, received_at) >= now() - (%s * interval '1 minute') "
        "GROUP BY 1",
        WINDOW_MINUTES,
    )
    counts = {str(r["state"]).lower(): int(r["n"]) for r in rows if r["state"] is not None}
    wall = await ctx.db.fetchrow(
        "SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY wall_s) AS p95, count(*) AS n, "
        "COALESCE(sum(wall_s), 0) AS total FROM query_events "
        "WHERE NOT internal AND end_time >= now() - (%s * interval '1 minute') AND wall_s IS NOT NULL",
        WINDOW_MINUTES,
    )
    return query_families(counts, wall)


async def _incidents(ctx: Any) -> list[Family]:
    # Exported only when the incidents feature installed its view; the exporter never creates it.
    present = await ctx.db.fetchval("SELECT to_regclass('incidents_open') IS NOT NULL")
    if not present:
        return []
    fam = Family("console_incidents_open", "Open (not resolved) Trino Console incidents.")
    fam.add(await ctx.db.fetchval("SELECT count(*) FROM incidents_open"))
    return [fam]


async def collect(ctx: Any) -> list[Family]:
    """All families for one scrape. A failing cluster read degrades to trino_up 0; a failing DB read raises."""
    families: list[Family] = []
    families += await _cluster(ctx)
    families += await _queries(ctx)
    families += await _incidents(ctx)
    return families
