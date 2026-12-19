"""run.finished consumer: stores the counts of every finished maintenance run."""

from __future__ import annotations

import inspect
from datetime import datetime
from typing import Any

from ...core.db import Jsonb


def _counts(run: dict[str, Any] | None) -> dict[str, Any]:
    """Result columns of the first statement that returned a row, as {column: value} (e.g. optimize counts)."""
    for st in (run or {}).get("statements") or []:
        result = st.get("result") or {}
        cols = result.get("columns") or []
        rows = result.get("rows") or []
        if cols and rows:
            return dict(zip(cols, rows[0], strict=False))
    return {}


def _iso(v: Any) -> Any:
    return v.isoformat() if isinstance(v, datetime) else v


async def handle_finished(ctx: Any, evt: dict[str, Any]) -> int:
    """Store one result row per policy action whose generated job produced this run. Returns rows inserted."""
    if evt.get("target_type") != "job" or not evt.get("target_id"):
        return 0
    matches = await ctx.db.fetch(
        "SELECT p.id AS policy_id, e.key AS action FROM iceberg_maintenance_policies p "
        "CROSS JOIN LATERAL jsonb_each_text(p.job_ids) AS e(key, value) WHERE e.value = %s",
        str(evt["target_id"]),
    )
    if not matches:
        return 0
    run_id = str(evt["run_id"])
    jobs = ctx.registry.service("jobs")
    run = None
    if jobs is not None:
        res = jobs.get_run(run_id)
        run = await res if inspect.isawaitable(res) else res
    payload = {
        "state": evt.get("state"),
        "error": evt.get("error"),
        "trigger": evt.get("trigger"),
        "started_at": _iso(evt.get("started_at")),
        "finished_at": _iso(evt.get("finished_at")),
        "counts": _counts(run),
    }
    inserted = 0
    for m in matches:
        dup = await ctx.db.fetchval(
            "SELECT 1 FROM iceberg_maintenance_results WHERE run_id = %s AND action = %s", run_id, m["action"],
        )
        if dup:
            continue
        await ctx.db.execute(
            "INSERT INTO iceberg_maintenance_results (policy_id, action, run_id, result) VALUES (%s, %s, %s, %s)",
            m["policy_id"], m["action"], run_id, Jsonb(payload),
        )
        inserted += 1
    return inserted


async def run(ctx: Any) -> None:
    """Supervised worker: one subscription for the life of the process."""
    async with ctx.bus.subscribe("run.finished") as sub:
        async for evt in sub:
            try:
                await handle_finished(ctx, evt)
            except Exception:
                ctx.log.exception("iceberg_maintenance run.finished handling failed")
