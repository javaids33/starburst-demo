"""Pure anomaly maths: baselines, robust z-score, cause rules. No I/O."""

from __future__ import annotations

import re
import statistics
from collections import Counter
from typing import Any

Z_DEFAULT = 3.5
MIN_RUNS_DEFAULT = 10
MIN_WALL_DEFAULT = 2.0
SLOWER_RATIO = 1.5
FASTER_RATIO = 0.5
MAD_FLOOR_FRAC = 0.05
BASELINE_RUNS = 100
CAUSES = ("queueing", "plan_change", "data_growth", "planning_slow", "connector_latency", "unknown")


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _vals(runs: list[dict[str, Any]], key: str) -> list[float]:
    return [x for x in (_num(r.get(key)) for r in runs) if x is not None]


def _median(xs: list[float]) -> float | None:
    return statistics.median(xs) if xs else None


def _p95(xs: list[float]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))]


def compute_baseline(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Baseline over the given (most recent) runs: median/MAD/p95 of wall plus medians of the cause signals."""
    runs = runs[:BASELINE_RUNS]
    walls = _vals(runs, "wall_s")
    med = _median(walls)
    mad = _median([abs(w - med) for w in walls]) if med is not None else None
    hashes = [r["plan_hash"] for r in runs if r.get("plan_hash")]
    mode = Counter(hashes).most_common(1)[0][0] if hashes else None
    return {
        "n": len(walls),
        "median_wall": med,
        "mad_wall": mad,
        "p95_wall": _p95(walls),
        "median_in_bytes": _median(_vals(runs, "physical_input_bytes")),
        "median_queued": _median(_vals(runs, "queued_s")),
        "median_planning": _median(_vals(runs, "planning_s")),
        "mode_plan_hash": mode,
    }


def robust_z(wall: float, median: float, mad: float | None) -> float:
    scale = max(mad or 0.0, MAD_FLOOR_FRAC * median)
    if scale <= 0:
        return 0.0
    return 0.6745 * (wall - median) / scale


def detect(
    wall: float,
    base: dict[str, Any],
    z_threshold: float = Z_DEFAULT,
    min_runs: int = MIN_RUNS_DEFAULT,
    min_wall_s: float = MIN_WALL_DEFAULT,
) -> dict[str, Any] | None:
    """-> {direction, ratio, zscore} when the run is an outlier against the baseline, else None."""
    median = base.get("median_wall")
    if not median or median <= 0 or (base.get("n") or 0) < min_runs:
        return None
    z = robust_z(wall, median, base.get("mad_wall"))
    ratio = wall / median
    if z > z_threshold and ratio >= SLOWER_RATIO and wall >= min_wall_s:
        return {"direction": "slower", "ratio": ratio, "zscore": z}
    if z < -z_threshold and ratio <= FASTER_RATIO:
        return {"direction": "faster", "ratio": ratio, "zscore": z}
    return None


def severity(direction: str, ratio: float, zscore: float) -> str:
    if direction != "slower":
        return "low"
    if ratio >= 3 or zscore >= 8:
        return "high"
    if ratio >= 2:
        return "medium"
    return "low"


# ---------------------------------------------------------------- causes

_DUR = re.compile(r"^\s*([0-9.]+(?:[eE][+-]?\d+)?)\s*(ns|us|\u00b5s|ms|s|m|h|d)?\s*$")
_UNIT_S = {"ns": 1e-9, "us": 1e-6, "\u00b5s": 1e-6, "ms": 1e-3, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}


def _dur_s(v: Any) -> float:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v) / 1000.0  # bare numbers are milliseconds
    if isinstance(v, str):
        m = _DUR.match(v)
        if m:
            return float(m.group(1)) * _UNIT_S[m.group(2) or "s"]
    return 0.0


def dominant_operator(operator_summaries: Any) -> dict[str, Any] | None:
    """The operator with the largest add-input + get-output + finish wall time."""
    if not isinstance(operator_summaries, list):
        return None
    best: dict[str, Any] | None = None
    for op in operator_summaries:
        if not isinstance(op, dict):
            continue
        t = sum(_dur_s(op.get(k)) for k in ("addInputWall", "getOutputWall", "finishWall"))
        if best is None or t > best["wall_s"]:
            best = {
                "operator": op.get("operatorType"),
                "plan_node_id": op.get("planNodeId"),
                "stage_id": op.get("stageId"),
                "wall_s": t,
            }
    return best


def _snapshots(io_inputs: Any) -> set[str]:
    out: set[str] = set()
    for i in io_inputs or []:
        if isinstance(i, dict) and i.get("snapshotId") is not None:
            out.add(f"{i.get('fqn')}@{i['snapshotId']}")
    return out


def _records(io_inputs: Any) -> float | None:
    total, seen = 0.0, False
    for i in io_inputs or []:
        if not isinstance(i, dict):
            continue
        v = _num(i.get("totalRecords"))
        if v is None:
            v = _num(i.get("physicalInputRows"))
        if v is not None:
            total += v
            seen = True
    return total if seen else None


def find_causes(run: dict[str, Any], base: dict[str, Any], prior: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """All matching cause rules in priority order (queueing, plan_change, data_growth, planning_slow,
    connector_latency); [{'cause': 'unknown'}] when none match. `prior` is newest-first."""
    out: list[dict[str, Any]] = []
    wall = _num(run.get("wall_s")) or 0.0
    queued = _num(run.get("queued_s")) or 0.0
    mq = base.get("median_queued") or 0.0

    queueing = False
    if wall > 0 and (queued / wall > 0.4 or (queued >= 0.5 and queued > 3 * mq)):
        queueing = True
        out.append({
            "cause": "queueing", "queued_s": queued, "queued_fraction": queued / wall if wall else None,
            "baseline_queued_s": mq, "resource_group": run.get("resource_group"),
        })

    ph, mode = run.get("plan_hash"), base.get("mode_plan_hash")
    if ph and mode and ph != mode:
        out.append({"cause": "plan_change", "plan_hash": ph, "baseline_plan_hash": mode})

    bytes_ = _num(run.get("physical_input_bytes"))
    mb = base.get("median_in_bytes")
    growth: dict[str, Any] | None = None
    if bytes_ is not None and mb and bytes_ > 1.3 * mb:
        growth = {"cause": "data_growth", "input_bytes": bytes_, "baseline_input_bytes": mb, "bytes_ratio": bytes_ / mb}
    else:
        cur = run.get("io_inputs")
        cur_snap = _snapshots(cur)
        prev = next((p for p in prior if _snapshots(p.get("io_inputs"))), None)
        if cur_snap and prev is not None and cur_snap != _snapshots(prev.get("io_inputs")):
            base_recs = _median([r for r in (_records(p.get("io_inputs")) for p in prior) if r])
            recs = _records(cur)
            if recs is not None and base_recs and recs >= 1.3 * base_recs:
                growth = {
                    "cause": "data_growth", "records": recs, "baseline_records": base_recs,
                    "records_ratio": recs / base_recs, "snapshots": sorted(cur_snap),
                }
    if growth:
        out.append(growth)

    planning = _num(run.get("planning_s")) or 0.0
    mp = base.get("median_planning") or 0.0
    if planning >= 0.5 and planning > 3 * mp:
        out.append({"cause": "planning_slow", "planning_s": planning, "baseline_planning_s": mp})

    cpu = _num(run.get("cpu_s"))
    if (
        not queueing and bytes_ is not None and mb is not None and abs(bytes_ - mb) <= 0.2 * mb
        and cpu is not None and wall > 0 and cpu / wall < 0.3
    ):
        out.append({
            "cause": "connector_latency", "cpu_wall_ratio": cpu / wall,
            "dominant_operator": dominant_operator(run.get("operator_summaries")),
        })

    return out or [{"cause": "unknown"}]
