# ruff: noqa: E501
"""Capacity-plane metrics: cluster samples folded into hours, resource-group samples, concurrency by weekday and hour."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Any

from . import capacity
from .common import bucket_of, clamp_days, iso, label, num, ratio, since_of

QUEUE_THRESHOLD = 1.0  # mean queued queries in an hour that counts as "a queue formed"


def seeded_info(rows: list[dict[str, Any]]) -> dict[str, Any]:
    sim = sum(1 for r in rows if r.get("simulated"))
    return {"seeded": sim > 0, "seeded_hours": sim, "live_hours": len(rows) - sim,
            "note": "includes seeded history (simulated, not live)" if sim else None}


def _series_bucket(rows: list[dict[str, Any]], bucket: str, agg: dict[str, str]) -> list[dict[str, Any]]:
    """Re-bucket hourly rows to days (mean/max/sum per column) keeping the simulated flag (any)."""
    if bucket == "hour":
        return [{"t": label(r["hour"], "hour"), **{k: r.get(k) for k in agg}, "simulated": bool(r["simulated"])} for r in rows]
    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by[label(r["hour"], "day")].append(r)
    out = []
    for t, rs in sorted(by.items()):
        row: dict[str, Any] = {"t": t, "simulated": any(r["simulated"] for r in rs)}
        for k, how in agg.items():
            vals = [r[k] for r in rs if r.get(k) is not None]
            row[k] = None if not vals else (max(vals) if how == "max" else sum(vals) if how == "sum" else sum(vals) / len(vals))
        out.append(row)
    return out


# ------------------------------------------------------------------------------------------ cpu
def shape_cpu(rows: list[dict[str, Any]], bucket: str) -> dict[str, Any]:
    series = _series_bucket(rows, bucket, {"cpu_avg": "mean", "cpu_max": "max"})
    for s in series:
        s["cpu_avg_pct"] = None if s["cpu_avg"] is None else round(s["cpu_avg"] * 100, 1)
        s["cpu_max_pct"] = None if s["cpu_max"] is None else round(s["cpu_max"] * 100, 1)
    vals = [r["cpu_avg"] for r in rows if r.get("cpu_avg") is not None]
    peak = max((r["cpu_max"] for r in rows if r.get("cpu_max") is not None), default=None)
    return {"series": series, "mean_pct": round(100 * sum(vals) / len(vals), 1) if vals else None,
            "peak_pct": None if peak is None else round(100 * peak, 1),
            "hours_above_80": sum(1 for r in rows if (r.get("cpu_avg") or 0) >= 0.8), **seeded_info(rows)}


# ------------------------------------------------------------------------------------------ churn
def shape_churn(rows: list[dict[str, Any]], bucket: str) -> dict[str, Any]:
    series = _series_bucket(rows, bucket, {"nodes_min": "min", "nodes_max": "max", "node_joins": "sum", "node_leaves": "sum"})
    events = [{"t": iso(r["hour"]), "joins": r["node_joins"], "leaves": r["node_leaves"], "nodes_min": r["nodes_min"], "nodes_max": r["nodes_max"],
               "simulated": bool(r["simulated"])} for r in rows if r["node_joins"] or r["node_leaves"]]
    return {"series": series, "events": events[-40:], "joins": sum(r["node_joins"] for r in rows), "leaves": sum(r["node_leaves"] for r in rows),
            "nodes_now": rows[-1]["nodes_max"] if rows else None, **seeded_info(rows)}


# ------------------------------------------------------------------------------------------ headroom
def shape_headroom(rows: list[dict[str, Any]], peaks: dict[Any, int], bucket: str) -> dict[str, Any]:
    enriched = []
    for r in rows:
        used, mx = r.get("heap_used_max"), r.get("heap_max")
        enriched.append({**r, "heap_pct": round(100 * used / mx, 1) if used and mx else None,
                         "query_peak_pct": round(100 * peaks.get(r["hour"], 0) / mx, 2) if mx else None})
    series = _series_bucket(enriched, bucket, {"heap_pct": "max", "query_peak_pct": "max"})
    pcts = [r["heap_pct"] for r in enriched if r["heap_pct"] is not None]
    last = enriched[-1] if enriched else {}
    return {"series": series, "peak_heap_pct": max(pcts, default=None), "min_headroom_pct": None if not pcts else round(100 - max(pcts), 1),
            "heap_max_bytes": last.get("heap_max"), "largest_query_peak_bytes": max(peaks.values(), default=0), **seeded_info(rows)}


# ------------------------------------------------------------------------------------------ autoscale lag
def detect_autoscale_lag(rows: list[dict[str, Any]], threshold: float = QUEUE_THRESHOLD) -> list[dict[str, Any]]:
    """Runs of consecutive hours with a queue (queued_avg >= threshold) during which the node count did not grow.

    lag_hours = hours from the queue forming until the first hour in which nodes were added (None: never scaled during the queue).
    A queue that grew nodes in its first hour is not reported."""
    out: list[dict[str, Any]] = []
    i, n = 0, len(rows)
    while i < n:
        if (rows[i].get("queued_avg") or 0) < threshold:
            i += 1
            continue
        j = i
        while j + 1 < n and (rows[j + 1].get("queued_avg") or 0) >= threshold and rows[j + 1]["hour"] - rows[j]["hour"] == timedelta(hours=1):
            j += 1
        base = rows[i]["nodes_min"] or 0
        k = next((x for x in range(i, min(j + 2, n)) if (rows[x]["nodes_max"] or 0) > base), None)
        lag = None if k is None else k - i
        if lag != 0:
            seg = rows[i:j + 1]
            out.append({"start": iso(rows[i]["hour"]), "end": iso(rows[j]["hour"] + timedelta(hours=1)), "hours": j - i + 1,
                        "peak_queued": max((r.get("queued_max") or 0) for r in seg), "mean_queued": num(sum(r["queued_avg"] for r in seg) / len(seg), 1),
                        "nodes_at_start": base, "nodes_peak": max((r["nodes_max"] or 0) for r in rows[i:(k or j) + 1]),
                        "lag_hours": lag, "scaled": k is not None, "simulated": any(r["simulated"] for r in seg)})
        i = j + 1
    return out


def shape_autoscale(rows: list[dict[str, Any]], bucket: str) -> dict[str, Any]:
    eps = detect_autoscale_lag(rows)
    series = _series_bucket(rows, "hour", {"queued_avg": "mean", "nodes_max": "max"})
    lags = [e["lag_hours"] for e in eps if e["lag_hours"] is not None]
    return {"episodes": eps, "series": series[-336:], "episode_count": len(eps), "mean_lag_hours": round(sum(lags) / len(lags), 1) if lags else None,
            "queued_hours": sum(1 for r in rows if (r.get("queued_avg") or 0) >= QUEUE_THRESHOLD), "threshold": QUEUE_THRESHOLD, **seeded_info(rows)}


# ------------------------------------------------------------------------------------------ resource groups
def shape_rg(rows: list[dict[str, Any]], limits: dict[str, tuple[int, int]], bucket: str) -> dict[str, Any]:
    per: dict[str, dict[str, Any]] = {}
    by_t: dict[str, dict[str, Any]] = {}
    for r in rows:
        rg = r["rg"]
        hard, max_q = limits.get(rg, (None, None))
        p = per.setdefault(rg, {"rg": rg, "hard_concurrency_limit": hard, "max_queued_limit": max_q, "running_peak": 0, "queued_peak": 0,
                                "running_sum": 0, "samples": 0, "saturated_hours": 0, "queued_hours": 0, "hours": 0, "simulated": False})
        p["running_peak"] = max(p["running_peak"], r["running_max"])
        p["queued_peak"] = max(p["queued_peak"], r["queued_max"])
        p["running_sum"] += r["running_sum"]
        p["samples"] += r["samples"]
        p["hours"] += 1
        p["saturated_hours"] += 1 if hard and r["running_max"] >= hard else 0
        p["queued_hours"] += 1 if r["queued_max"] > 0 else 0
        p["simulated"] = p["simulated"] or bool(r["simulated"])
        if hard:
            t = label(r["hour"], bucket)
            row = by_t.setdefault(t, {"t": t, "simulated": False})
            row[rg] = max(row.get(rg, 0), round(100 * r["running_max"] / hard, 1))
            row["simulated"] = row["simulated"] or bool(r["simulated"])
    groups = []
    for p in per.values():
        hard = p["hard_concurrency_limit"]
        groups.append({**{k: v for k, v in p.items() if k not in ("running_sum", "samples")},
                       "running_avg": round(p["running_sum"] / p["samples"], 2) if p["samples"] else 0.0,
                       "peak_saturation": ratio(p["running_peak"], hard), "queue_fill": ratio(p["queued_peak"], p["max_queued_limit"])})
    return {"groups": sorted(groups, key=lambda g: -(g["peak_saturation"] or 0)), "series": [by_t[k] for k in sorted(by_t)],
            "series_keys": sorted({g["rg"] for g in groups if g["hard_concurrency_limit"]}), **seeded_info(rows)}


# ------------------------------------------------------------------------------------------ heat map
def shape_heatmap(rows: list[dict[str, Any]]) -> dict[str, Any]:
    sums = [[0.0] * 24 for _ in range(7)]
    cnt = [[0] * 24 for _ in range(7)]
    for r in rows:
        h = r["hour"]
        sums[h.weekday()][h.hour] += r.get("running_avg") or 0
        cnt[h.weekday()][h.hour] += 1
    matrix = [[round(sums[d][h] / cnt[d][h], 2) if cnt[d][h] else 0.0 for h in range(24)] for d in range(7)]
    flat = [(matrix[d][h], d, h) for d in range(7) for h in range(24)]
    peak = max(flat)
    return {"matrix": matrix, "peak": {"running": peak[0], "weekday": peak[1], "hour": peak[2]}, **seeded_info(rows)}


COLS = ("hour, samples, nodes_min, nodes_max, nodes_avg, cpu_avg, cpu_max, heap_used_avg, heap_used_max, heap_max, running_avg, "
        "running_max, queued_avg, queued_max, node_joins, node_leaves, simulated")


async def _hours(ctx: Any, since: Any) -> list[dict[str, Any]]:
    return await ctx.db.fetch(f"SELECT {COLS} FROM platform_metrics_capacity WHERE hour >= %s ORDER BY hour", since)


async def build(ctx: Any, days: float) -> dict[str, Any]:
    from . import catalog

    d = clamp_days(days)
    since, bucket = since_of(d), bucket_of(d)
    out: dict[str, Any] = {}
    rows: list[dict[str, Any]] = []
    try:
        rows = await _hours(ctx, since)
    except Exception as e:
        ctx.log.warning("platform_metrics capacity read failed", exc_info=True)
        err = str(e)[:300]
        return {"tab": "capacity", "window": {"days": d, "since": iso(since), "bucket": bucket},
                "metrics": {m: {**catalog.info(m), "error": err} for m in catalog.for_tab("capacity")}}
    peaks_rows = await ctx.db.fetch("SELECT hour, max(peak_mem_max) AS p FROM platform_metrics_hourly WHERE hour >= %s GROUP BY 1", since)
    peaks = {r["hour"]: int(r["p"] or 0) for r in peaks_rows}
    rg_rows = await ctx.db.fetch("SELECT hour, rg, samples, running_sum, running_max, queued_sum, queued_max, simulated "
                                 "FROM platform_metrics_rg WHERE hour >= %s ORDER BY hour", since)
    limits = await capacity.resource_group_limits(ctx.db)
    shaped = {
        "cpu_utilisation": lambda: shape_cpu(rows, bucket), "node_churn": lambda: shape_churn(rows, bucket),
        "heap_headroom": lambda: shape_headroom(rows, peaks, bucket), "autoscale_lag": lambda: shape_autoscale(rows, bucket),
        "rg_saturation": lambda: shape_rg(rg_rows, limits, bucket), "concurrency_heatmap": lambda: shape_heatmap(rows),
    }
    for mid, fn in shaped.items():
        try:
            out[mid] = {**catalog.info(mid), **fn()}
        except Exception as e:
            ctx.log.warning("platform_metrics %s failed", mid, exc_info=True)
            out[mid] = {**catalog.info(mid), "error": str(e)[:300]}
    sim = sum(1 for r in rows if r["simulated"])
    return {"tab": "capacity", "window": {"days": d, "since": iso(since), "bucket": bucket}, "metrics": out,
            "history": {"hours": len(rows), "seeded_hours": sim, "live_hours": len(rows) - sim}}


async def capacity_plane(ctx: Any, days: float = 7) -> dict[str, Any]:
    return await build(ctx, days)

