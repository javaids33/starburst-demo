# ruff: noqa: E501
"""Capacity rollups: hourly cluster samples, resource-group samples, hourly cost, and the seeded history backfill.

Live data: `cluster_overview_samples` (every 15 s, 7 day retention) is folded into `platform_metrics_capacity` by
hour (incremental: the hours since the last run are recomputed, so a half-finished hour is simply refreshed).
Resource-group running/queued are sampled from system.runtime.queries each tick.
Seeded data: `backfill` writes simulated hours (simulated = true). A live hour always replaces a simulated one;
a simulated hour never replaces a live one.
"""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta
from typing import Any

from console_api.core.tags import console_tags

HOUR = "(date_trunc('hour', {c} AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')"
STATE_CAPACITY = "capacity_through"
SLOTS_PER_NODE = 5
BASE_NODES = 3
HEAP_PER_NODE = 24 * 1024**3
DEFAULT_LIMITS = {"adhoc": (10, 100), "dashboards": (8, 200), "workflows": (4, 100), "prod": (10, 100)}
RG_WEIGHTS = {"prod": 0.35, "dashboards": 0.25, "adhoc": 0.25, "workflows": 0.15}

CAPACITY_COLS = ("samples", "nodes_min", "nodes_max", "nodes_avg", "cpu_avg", "cpu_max", "heap_used_avg", "heap_used_max",
                 "heap_max", "running_avg", "running_max", "queued_avg", "queued_max", "node_joins", "node_leaves", "simulated")
CAPACITY_UPSERT = (
    f"INSERT INTO platform_metrics_capacity (hour, {', '.join(CAPACITY_COLS)}) VALUES (%s{', %s' * len(CAPACITY_COLS)}) "
    f"ON CONFLICT (hour) DO UPDATE SET {', '.join(f'{c} = EXCLUDED.{c}' for c in CAPACITY_COLS)} "
    "WHERE platform_metrics_capacity.simulated"
)
RG_UPSERT = (
    "INSERT INTO platform_metrics_rg (hour, rg, samples, running_sum, running_max, queued_sum, queued_max, simulated) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (hour, rg) DO UPDATE SET "
    "samples = EXCLUDED.samples, running_sum = EXCLUDED.running_sum, running_max = EXCLUDED.running_max, "
    "queued_sum = EXCLUDED.queued_sum, queued_max = EXCLUDED.queued_max, simulated = EXCLUDED.simulated "
    "WHERE platform_metrics_rg.simulated"
)

# ------------------------------------------------------------------------------------------------ live samples
FOLD_SQL = f"""
INSERT INTO platform_metrics_capacity (hour, {', '.join(CAPACITY_COLS)})
SELECT {HOUR.format(c='ts')}, count(*), min(active_nodes), max(active_nodes), avg(active_nodes), avg(cpu_load), max(cpu_load),
       avg(heap_used_bytes)::bigint, max(heap_used_bytes), max(heap_max_bytes), avg(running), max(running),
       avg(queued), max(queued), COALESCE(sum(GREATEST(d, 0)), 0), COALESCE(sum(GREATEST(-d, 0)), 0), false
FROM (SELECT *, active_nodes - lag(active_nodes) OVER (ORDER BY ts) AS d
      FROM cluster_overview_samples WHERE up AND ts >= %s - interval '1 hour') s
WHERE ts >= %s GROUP BY 1
ON CONFLICT (hour) DO UPDATE SET {', '.join(f'{c} = EXCLUDED.{c}' for c in CAPACITY_COLS)}
"""


async def get_state(db: Any, key: str) -> str | None:
    return await db.fetchval("SELECT value FROM platform_metrics_state WHERE key = %s", key)


async def set_state(db: Any, key: str, value: str) -> None:
    await db.execute(
        "INSERT INTO platform_metrics_state (key, value, updated_at) VALUES (%s, %s, now()) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()", key, value)


async def fold_samples(db: Any) -> int:
    """Recompute the hours since the last run from cluster_overview_samples. Returns hours written."""
    since_s = await get_state(db, STATE_CAPACITY)
    if since_s:
        since = datetime.fromisoformat(since_s)
    else:
        since = await db.fetchval("SELECT min(ts) FROM cluster_overview_samples WHERE up")
    if since is None:
        return 0
    since = since.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    n = await db.execute(FOLD_SQL, since, since)
    last = await db.fetchval("SELECT max(ts) FROM cluster_overview_samples WHERE up")
    if last is not None:
        await set_state(db, STATE_CAPACITY, last.astimezone(UTC).replace(minute=0, second=0, microsecond=0).isoformat())
    return int(n or 0)


RG_SQL = ("SELECT array_join(resource_group_id, '.') AS rg, state, count(*) AS n FROM system.runtime.queries "
          "WHERE state IN ('RUNNING', 'QUEUED', 'WAITING_FOR_RESOURCES', 'DISPATCHING') AND resource_group_id IS NOT NULL "
          "GROUP BY 1, 2")


def rg_counts(rows: list[list[Any]]) -> dict[str, tuple[int, int]]:
    """[[rg, state, n]] -> {rg: (running, queued)}."""
    out: dict[str, list[int]] = {}
    for rg, state, n in rows:
        c = out.setdefault(str(rg or "global"), [0, 0])
        c[0 if state == "RUNNING" else 1] += int(n)
    return {k: (v[0], v[1]) for k, v in out.items()}


async def sample_resource_groups(ctx: Any, now: datetime | None = None) -> dict[str, tuple[int, int]]:
    """One sample of running/queued per resource group, folded into this hour's row (live rows replace simulated)."""
    if ctx.trino is None:
        return {}
    res = await ctx.trino.execute(RG_SQL, source="console-internal", client_tags=console_tags("platform_metrics", kind="sampler"))
    if getattr(res, "error", None):
        return {}
    counts = rg_counts(list(res.rows))
    hour = (now or datetime.now(UTC)).replace(minute=0, second=0, microsecond=0)
    for rg, (run, que) in counts.items():
        await ctx.db.execute(
            "INSERT INTO platform_metrics_rg (hour, rg, samples, running_sum, running_max, queued_sum, queued_max, simulated) "
            "VALUES (%s, %s, 1, %s, %s, %s, %s, false) ON CONFLICT (hour, rg) DO UPDATE SET "
            "samples = CASE WHEN platform_metrics_rg.simulated THEN 1 ELSE platform_metrics_rg.samples + 1 END, "
            "running_sum = CASE WHEN platform_metrics_rg.simulated THEN EXCLUDED.running_sum "
            "ELSE platform_metrics_rg.running_sum + EXCLUDED.running_sum END, "
            "running_max = CASE WHEN platform_metrics_rg.simulated THEN EXCLUDED.running_max "
            "ELSE GREATEST(platform_metrics_rg.running_max, EXCLUDED.running_max) END, "
            "queued_sum = CASE WHEN platform_metrics_rg.simulated THEN EXCLUDED.queued_sum "
            "ELSE platform_metrics_rg.queued_sum + EXCLUDED.queued_sum END, "
            "queued_max = CASE WHEN platform_metrics_rg.simulated THEN EXCLUDED.queued_max "
            "ELSE GREATEST(platform_metrics_rg.queued_max, EXCLUDED.queued_max) END, simulated = false",
            hour, rg, run, run, que, que)
    return counts


COST_SQL = f"""
INSERT INTO platform_metrics_cost (hour, resource_group, queries, cost_usd)
SELECT {HOUR.format(c='end_time')}, COALESCE(NULLIF(resource_group, ''), 'unassigned'), count(*), sum(cost_total_usd)
FROM cost_model_query c WHERE end_time >= %s
  AND NOT EXISTS (SELECT 1 FROM query_events e WHERE e.query_id = c.query_id AND e.internal)
GROUP BY 1, 2
ON CONFLICT (hour, resource_group) DO UPDATE SET queries = EXCLUDED.queries, cost_usd = EXCLUDED.cost_usd
"""


async def refresh_cost(db: Any, lookback_hours: int = 72, full: bool = False) -> None:
    """Replace the recent hours of the cost rollup from cost_model_query (None-safe: the feature is optional)."""
    since = datetime(1970, 1, 1, tzinfo=UTC) if full else datetime.now(UTC) - timedelta(hours=lookback_hours)
    try:
        await db.execute("DELETE FROM platform_metrics_cost WHERE hour >= %s", since)
        await db.execute(COST_SQL, since)
    except Exception:  # cost_model not installed
        return


# ------------------------------------------------------------------------------------------------ seeded history
EPISODES = [  # day_offset counts back from the end of the window
    {"kind": "autoscale_lag", "day_offset": 19, "start_hour": 13, "hours": 7, "peak_load": 26, "react_after": 2, "scale_to": 6, "hold": 3},
    {"kind": "node_churn", "day_offset": 12, "start_hour": 9, "hours": 5, "flaps": [(0, -1), (1, 1), (3, -1), (4, 1)]},
    {"kind": "autoscale_lag", "day_offset": 6, "start_hour": 14, "hours": 6, "peak_load": 22, "react_after": 3, "scale_to": 5, "hold": 2},
    {"kind": "node_churn", "day_offset": 2, "start_hour": 3, "hours": 3, "flaps": [(0, -1), (1, 2)]},
]


def diurnal(hour: datetime) -> float:
    """Fallback demand index 0..1 when there is no query history: office hours, quiet weekends."""
    h = hour.hour
    base = 0.15 + 0.85 * math.exp(-((h - 13) ** 2) / 24.0)
    return base * (0.3 if hour.weekday() >= 5 else 1.0)


def demand_index(counts: dict[datetime, float], hours: list[datetime]) -> dict[datetime, float]:
    vals = sorted(v for v in counts.values() if v > 0)
    if len(vals) < 24:
        return {h: diurnal(h) for h in hours}
    p95 = vals[int(len(vals) * 0.95) - 1] or 1.0
    return {h: min(counts.get(h, 0.0) / p95, 1.0) for h in hours}


def simulate_capacity(hours: list[datetime], demand: dict[datetime, float], limits: dict[str, tuple[int, int]],
                      seed: int = 7, episodes: list[dict[str, Any]] | None = None, end: datetime | None = None
                      ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Deterministic simulated hours. Returns (capacity rows, rg rows, episodes with their concrete hours)."""
    rng = random.Random(seed)
    end = end or (hours[-1] + timedelta(hours=1))
    eps = []
    for e in (EPISODES if episodes is None else episodes):
        day = (end - timedelta(days=e["day_offset"])).replace(hour=e["start_hour"], minute=0, second=0, microsecond=0)
        eps.append({**e, "start": day, "end": day + timedelta(hours=e["hours"])})
    nodes: dict[datetime, tuple[int, int, int, int, int]] = {}  # hour -> (min, max, joins, leaves, nodes at hour end)
    boost: dict[datetime, float] = {}
    for e in eps:
        s = e["start"]
        if e["kind"] == "autoscale_lag":
            for k in range(e["hours"]):
                boost[s + timedelta(hours=k)] = e["peak_load"] * (1.0 if k < e["hours"] - 1 else 0.6)
            up_at = s + timedelta(hours=e["react_after"])
            down_at = up_at + timedelta(hours=e["hold"])
            for k in range(e["hours"] + 4):
                t = s + timedelta(hours=k)
                to = e["scale_to"]
                if t == up_at:
                    nodes[t] = (BASE_NODES, to, to - BASE_NODES, 0, to)
                elif up_at < t < down_at:
                    nodes[t] = (to, to, 0, 0, to)
                elif t == down_at:
                    nodes[t] = (BASE_NODES, to, 0, to - BASE_NODES, BASE_NODES)
        else:
            cur = BASE_NODES
            for off, delta in e["flaps"]:
                t = s + timedelta(hours=off)
                lo, hi, j, lv, _ = nodes.get(t, (cur, cur, 0, 0, cur))
                cur += delta
                nodes[t] = (min(lo, cur), max(hi, cur), j + max(delta, 0), lv + max(-delta, 0), cur)
    cap_rows, rg_rows = [], []
    level = BASE_NODES
    for h in hours:
        n_lo, n_hi, joins, leaves, end_n = nodes.get(h, (level, level, 0, 0, level))
        at_start = level
        load = 1.5 + demand.get(h, 0.0) * 12 + rng.uniform(-0.8, 0.8)
        load = max(boost.get(h, 0.0), load) if h in boost else load
        slots = max(at_start, 1) * SLOTS_PER_NODE
        running = min(load, slots)
        queued = max(load - slots, 0.0)
        cpu = min(0.97, max(0.04, 0.08 + 0.8 * running / slots + rng.uniform(-0.04, 0.04)))
        nodes_avg = (n_lo + n_hi) / 2 if n_lo != n_hi else float(n_lo)
        heap_max = n_hi * HEAP_PER_NODE
        heap_used = heap_max * min(0.92, 0.28 + 0.45 * running / slots + rng.uniform(-0.03, 0.03))
        cap_rows.append(dict(hour=h, samples=240, nodes_min=n_lo, nodes_max=n_hi, nodes_avg=nodes_avg, cpu_avg=round(cpu, 4),
                             cpu_max=round(min(1.0, cpu + 0.08), 4), heap_used_avg=int(heap_used), heap_used_max=int(heap_used * 1.06),
                             heap_max=int(heap_max), running_avg=round(running, 2), running_max=min(int(running * 1.2) + 1, slots),
                             queued_avg=round(queued, 2), queued_max=int(math.ceil(queued * 1.5)), node_joins=joins, node_leaves=leaves))
        level = end_n
        for rg, w in RG_WEIGHTS.items():
            hard, max_q = limits.get(rg, DEFAULT_LIMITS[rg])
            r_raw = running * w
            r = min(r_raw, hard)
            q = queued * w + max(r_raw - hard, 0.0)
            rg_rows.append(dict(hour=h, rg=rg, samples=60, running_sum=int(round(r * 60)), running_max=min(int(math.ceil(r * 1.2)), hard),
                                queued_sum=int(round(min(q, max_q) * 60)), queued_max=int(min(math.ceil(q * 1.5), max_q))))
    return cap_rows, rg_rows, eps


SIM_AUDIT = [  # (days ago, kind, action, subject, detail)
    (27, "member", "add", "pm_seed_analyst1", {"team": "analytics", "role": "viewer"}),
    (24, "grant", "add", "finance -> iceberg.finance_mart", {"team": "finance", "catalog": "iceberg", "schema": "finance_mart", "allow_write": False}),
    (21, "mapping", "add", "group:data-eng", {"team": "data-eng", "match_type": "group", "pattern": "data-eng"}),
    (17, "member", "add", "pm_seed_contractor", {"team": "marketing", "role": "editor"}),
    (13, "grant", "change", "marketing -> iceberg.marketing_mart", {"allow_write": True}),
    (9, "member", "remove", "pm_seed_contractor", {"team": "marketing"}),
    (6, "grant", "add", "product -> iceberg.product_mart", {"team": "product", "catalog": "iceberg", "schema": "product_mart", "allow_write": False}),
    (3, "mapping", "remove", "source_prefix:adhoc-", {"team": "analytics"}),
    (1, "grant", "remove", "finance -> iceberg.raw_finance", {"team": "finance", "catalog": "iceberg", "schema": "raw_finance"}),
]


async def resource_group_limits(db: Any) -> dict[str, tuple[int, int]]:
    try:
        rows = await db.fetch("SELECT name, hard_concurrency_limit, max_queued FROM trino_rg.resource_groups WHERE parent IS NULL")
    except Exception:
        return dict(DEFAULT_LIMITS)
    out = {r["name"]: (int(r["hard_concurrency_limit"]), int(r["max_queued"])) for r in rows}
    return {**DEFAULT_LIMITS, **out}


async def query_demand(db: Any, start: datetime) -> dict[datetime, float]:
    rows = await db.fetch(
        f"SELECT {HOUR.format(c='end_time')} AS hour, count(*) AS n FROM query_events "
        "WHERE NOT internal AND end_time >= %s GROUP BY 1", start)
    return {r["hour"].astimezone(UTC): float(r["n"]) for r in rows}


async def backfill(ctx: Any, days: int = 30, seed: int = 7, now: datetime | None = None) -> dict[str, Any]:
    """Write `days` of simulated capacity history (hours, resource-group saturation, a grant/role audit sample).

    Everything it writes carries simulated = true and is never presented as live. Re-running replaces earlier
    simulated rows; live hours are left alone."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    end = now.replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(days=days)
    hours = [start + timedelta(hours=i) for i in range(days * 24)]
    demand = demand_index(await query_demand(ctx.db, start), hours)
    limits = await resource_group_limits(ctx.db)
    cap, rgs, eps = simulate_capacity(hours, demand, limits, seed, end=end)
    async with ctx.db.transaction() as tx:
        # replace, not merge: simulated hours of an earlier backfill that fall outside this range would otherwise stay
        await tx.execute("DELETE FROM platform_metrics_capacity WHERE simulated")
        await tx.execute("DELETE FROM platform_metrics_rg WHERE simulated")
        await tx.executemany(CAPACITY_UPSERT, [(r["hour"], *(r.get(c) if c != "simulated" else True for c in CAPACITY_COLS)) for r in cap])
        await tx.executemany(RG_UPSERT, [(r["hour"], r["rg"], r["samples"], r["running_sum"], r["running_max"],
                                          r["queued_sum"], r["queued_max"], True) for r in rgs])
        await tx.execute("DELETE FROM platform_metrics_audit WHERE simulated")
        await tx.executemany(
            "INSERT INTO platform_metrics_audit (ts, kind, action, subject, detail, simulated) VALUES (%s, %s, %s, %s, %s, true)",
            [(end - timedelta(days=d, hours=3), k, a, s, _jsonb(det)) for d, k, a, s, det in SIM_AUDIT if d <= days])
    return {"simulated": True, "days": days, "hours": len(cap), "resource_group_rows": len(rgs), "seed": seed,
            "episodes": [{"kind": e["kind"], "start": e["start"].isoformat(), "end": e["end"].isoformat()} for e in eps]}


def _jsonb(doc: dict[str, Any]) -> Any:
    from psycopg.types.json import Jsonb
    return Jsonb(doc)


async def clear_simulated(db: Any) -> dict[str, int]:
    out = {}
    for t in ("platform_metrics_capacity", "platform_metrics_rg", "platform_metrics_audit"):
        out[t] = int(await db.execute(f"DELETE FROM {t} WHERE simulated") or 0)
    return out
