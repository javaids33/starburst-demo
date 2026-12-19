"""Watermark consumer 'anomalies' (60s): flags FINISHED runs whose wall time is an outlier for their fingerprint."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from psycopg.types.json import Jsonb

from console_api.core import watermark

from . import detect

CONSUMER = "anomalies"
BATCH = 200
INTERVAL_S = 60.0
WINDOW_DAYS = 30

RUN_COLS = (
    "query_id, wall_s, queued_s, planning_s, cpu_s, physical_input_bytes, plan_hash, io_inputs, "
    "resource_group, end_time, completed_seq"
)


async def load_settings(db: Any) -> dict[str, Any]:
    row = await db.fetchrow("SELECT z, min_runs, min_wall_s FROM anomalies_settings WHERE id = 1")
    row = row or {}
    wall = row.get("min_wall_s")
    return {
        "z": float(row.get("z") or detect.Z_DEFAULT),
        "min_runs": int(row.get("min_runs") or detect.MIN_RUNS_DEFAULT),
        "min_wall_s": float(wall if wall is not None else detect.MIN_WALL_DEFAULT),
    }


async def prior_runs(db: Any, fingerprint: str, before_seq: int, at: datetime) -> list[dict[str, Any]]:
    """Up to 100 earlier FINISHED runs of the fingerprint inside the 30-day window, newest first."""
    return await db.fetch(
        f"SELECT {RUN_COLS} FROM query_events_completed "
        "WHERE fingerprint = %s AND state = 'FINISHED' AND NOT internal AND wall_s IS NOT NULL "
        "AND completed_seq < %s AND end_time > %s ORDER BY completed_seq DESC LIMIT %s",
        fingerprint, before_seq, at - timedelta(days=WINDOW_DAYS), detect.BASELINE_RUNS,
    )


async def upsert_baseline(db: Any, fingerprint: str) -> dict[str, Any] | None:
    runs = await db.fetch(
        "SELECT wall_s, queued_s, planning_s, physical_input_bytes, plan_hash FROM query_events_completed "
        "WHERE fingerprint = %s AND state = 'FINISHED' AND NOT internal AND wall_s IS NOT NULL "
        "AND end_time > now() - interval '30 days' ORDER BY completed_seq DESC LIMIT %s",
        fingerprint, detect.BASELINE_RUNS,
    )
    if not runs:
        return None
    b = detect.compute_baseline(runs)
    await db.execute(
        "INSERT INTO anomalies_baselines (fingerprint, n, median_wall, mad_wall, p95_wall, median_in_bytes, "
        "median_queued, median_planning, mode_plan_hash, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s, now()) "
        "ON CONFLICT (fingerprint) DO UPDATE SET n = EXCLUDED.n, median_wall = EXCLUDED.median_wall, "
        "mad_wall = EXCLUDED.mad_wall, p95_wall = EXCLUDED.p95_wall, median_in_bytes = EXCLUDED.median_in_bytes, "
        "median_queued = EXCLUDED.median_queued, median_planning = EXCLUDED.median_planning, "
        "mode_plan_hash = EXCLUDED.mode_plan_hash, updated_at = now()",
        fingerprint, b["n"], b["median_wall"], b["mad_wall"], b["p95_wall"], b["median_in_bytes"],
        b["median_queued"], b["median_planning"], b["mode_plan_hash"],
    )
    return b


async def evaluate(ctx: Any, row: dict[str, Any], s: dict[str, Any]) -> dict[str, Any] | None:
    """Evaluate one completed row; returns the stored anomaly (or None). Idempotent per query_id."""
    fp, wall = row.get("fingerprint"), row.get("wall_s")
    if row.get("state") != "FINISHED" or not fp or wall is None:
        return None
    at = row.get("end_time") or datetime.now(UTC)
    prior = await prior_runs(ctx.db, fp, int(row["completed_seq"]), at)
    if len(prior) < s["min_runs"]:
        return None
    base = detect.compute_baseline(prior)
    hit = detect.detect(float(wall), base, s["z"], s["min_runs"], s["min_wall_s"])
    if hit is None:
        return None
    causes = detect.find_causes(row, base, prior) if hit["direction"] == "slower" else _faster_causes(row, base)
    sev = detect.severity(hit["direction"], hit["ratio"], hit["zscore"])
    details = {"primary": causes[0]["cause"], "matches": causes,
               "baseline": {k: base[k] for k in ("n", "median_wall", "mad_wall", "p95_wall")}}
    saved = await ctx.db.fetchrow(
        "INSERT INTO anomalies_anomalies (query_id, fingerprint, user_name, direction, wall_s, baseline_median, "
        "ratio, zscore, cause, cause_details, severity) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (query_id) DO NOTHING RETURNING *",
        row["query_id"], fp, row.get("user_name"), hit["direction"], float(wall), base["median_wall"],
        hit["ratio"], hit["zscore"], causes[0]["cause"], Jsonb(details), sev,
    )
    if saved is None:
        return None
    keys = ("id", "query_id", "fingerprint", "direction", "cause", "severity")
    ctx.bus.publish("anomaly.detected", {k: saved.get(k) for k in keys})
    if hit["direction"] == "slower" and sev == "high":
        await _open_incident(ctx, saved, causes[0]["cause"])
    return saved


def _faster_causes(row: dict[str, Any], base: dict[str, Any]) -> list[dict[str, Any]]:
    ph, mode = row.get("plan_hash"), base.get("mode_plan_hash")
    if ph and mode and ph != mode:
        return [{"cause": "plan_change", "plan_hash": ph, "baseline_plan_hash": mode}]
    return [{"cause": "unknown"}]


async def _open_incident(ctx: Any, a: dict[str, Any], cause: str) -> None:
    svc = ctx.registry.service("incidents")
    if svc is None:
        return
    try:
        await svc.open(
            kind="anomaly",
            title=f"Query {a['ratio']:.1f}x slower than baseline ({cause})",
            severity="warning",
            detail={"query_id": a["query_id"], "fingerprint": a["fingerprint"], "ratio": a["ratio"],
                    "cause": cause, "wall_s": a["wall_s"], "user": a.get("user_name")},
            dedup_key=f"anomaly:{a['fingerprint']}",
            source_feature="anomalies",
        )
    except Exception:
        ctx.log.exception("anomalies: failed to open incident")


async def detect_once(ctx: Any) -> int:
    """Process one watermark batch; returns rows read."""
    s = await load_settings(ctx.db)
    async with watermark.batch(ctx, CONSUMER, limit=BATCH, with_plans=True) as rows:
        for r in rows:
            await evaluate(ctx, r, s)
        for fp in sorted({r["fingerprint"] for r in rows if r.get("fingerprint") and r.get("state") == "FINISHED"}):
            await upsert_baseline(ctx.db, fp)
        return len(rows)


async def run(ctx: Any) -> None:
    while True:
        try:
            n = await detect_once(ctx)
        except Exception:
            ctx.log.exception("anomalies batch failed; retrying")
            n = 0
        if n < BATCH:
            await asyncio.sleep(INTERVAL_S)
