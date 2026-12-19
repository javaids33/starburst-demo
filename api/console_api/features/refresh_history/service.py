"""Unified refresh / scheduled-run history, built from other features' documented views.

Each source is optional: it is detected through information_schema and skipped when absent.
"""

from __future__ import annotations

import statistics
from datetime import UTC, datetime, timedelta
from typing import Any

from console_api.core.context import Ctx

SCHEMA = "console"
VIEWS = ("jobs_runs_v", "jobs_run_statements", "managed_mv_refreshes_v", "dags_runs_v", "schedules_schedules")
PER_SOURCE_LIMIT = 2000
# Generated MV refresh jobs are named mv.<fqn>. A failed run has no outputs, so the target comes from the name.
MV_TARGET_SQL = (
    "coalesce(r.outputs[1], CASE WHEN r.generated AND left(r.job_name, 3) = 'mv.' THEN substr(r.job_name, 4) END, '')"
)

_STATUS = {
    "succeeded": "succeeded", "success": "succeeded", "finished": "succeeded", "ok": "succeeded", "done": "succeeded",
    "failed": "failed", "failure": "failed", "error": "failed", "timed_out": "failed",
    "cancelled": "cancelled", "canceled": "cancelled", "skipped": "cancelled",
    "running": "running", "refreshing": "running", "queued": "queued", "pending": "queued",
}


def norm_status(state: Any) -> str:
    return _STATUS.get(str(state or "").lower(), str(state or "unknown").lower())


def _ts(v: Any) -> datetime | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=UTC)
    try:
        d = datetime.fromisoformat(str(v))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


async def available(ctx: Ctx) -> set[str]:
    rows = await ctx.db.fetch(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = %s AND table_name = ANY(%s)",
        SCHEMA, list(VIEWS),
    )
    return {r["table_name"] for r in rows}


def _run(kind: str, name: str, target: str | None, trigger: str | None, status: Any, started: Any, ended: Any,
         duration: Any, rows: Any, error: Any, qids: Any) -> dict[str, Any]:
    s, e = _ts(started), _ts(ended)
    dur = float(duration) if duration is not None else ((e - s).total_seconds() if s and e else None)
    return {
        "kind": kind, "name": name, "target_fqn": target, "trigger": trigger, "status": norm_status(status),
        "started_at": s, "ended_at": e, "duration_s": dur,
        "rows_written": int(rows) if rows is not None else None,
        "error": error, "query_ids": [q for q in (qids or []) if q],
    }


def _where(cols: dict[str, str], target: str | None, status: str | None, since: datetime | None,
           state_map: dict[str, list[str]] | None = None) -> tuple[str, list[Any]]:
    w, a = ["TRUE"], []
    if since is not None:
        w.append(f"{cols['started']} >= %s")
        a.append(since)
    if target:
        w.append(f"({cols['target']} = %s OR {cols['name']} = %s)")
        a += [target.lower(), target]
    if status and state_map and status in state_map:
        w.append(f"lower({cols['state']}) = ANY(%s)")
        a.append(state_map[status])
    return " AND ".join(w), a


def _states(status: str | None) -> list[str]:
    return sorted(k for k, v in _STATUS.items() if v == status) if status else []


async def collect(ctx: Ctx, *, target: str | None = None, status: str | None = None,
                  since: datetime | None = None) -> list[dict[str, Any]]:
    have = await available(ctx)
    smap = {status: _states(status)} if status else None
    out: list[dict[str, Any]] = []

    if "jobs_runs_v" in have:
        cols = {"started": "coalesce(r.started_at, r.queued_at)", "target": MV_TARGET_SQL,
                "name": "r.job_name", "state": "r.state"}
        w, a = _where(cols, target, status, since, smap)
        if "jobs_run_statements" in have:
            qsql = (
                "(SELECT array_agg(s.trino_query_id ORDER BY s.idx) FROM jobs_run_statements s "
                "WHERE s.run_id = r.run_id)"
            )
        else:
            qsql = "NULL::text[]"
        rsql = (
            "(SELECT sum(s.rows) FROM jobs_run_statements s WHERE s.run_id = r.run_id)"
            if "jobs_run_statements" in have else "NULL::bigint"
        )
        rows = await ctx.db.fetch(
            f"SELECT r.job_name, r.trigger, r.state, coalesce(r.started_at, r.queued_at) AS started_at, "
            f"r.finished_at, r.duration_s, r.error, r.outputs, r.generated, {rsql} AS rows_written, "
            f"{qsql} AS query_ids "
            f"FROM jobs_runs_v r WHERE {w} ORDER BY 4 DESC LIMIT {PER_SOURCE_LIMIT}", *a)
        for r in rows:
            outs = r.get("outputs") or []
            name = r["job_name"]
            is_mv = bool(r.get("generated")) and name.startswith("mv.")
            tgt = outs[0] if outs else (name[3:] if is_mv else None)
            out.append(_run("mv" if is_mv else "job", name, tgt, r.get("trigger"), r.get("state"),
                            r.get("started_at"), r.get("finished_at"), r.get("duration_s"), r.get("rows_written"),
                            r.get("error"), r.get("query_ids")))

    if "managed_mv_refreshes_v" in have:
        cols = {"started": "started_at", "target": "target_fqn", "name": "target_fqn", "state": "state"}
        w, a = _where(cols, target, status, since, smap)
        rows = await ctx.db.fetch(
            f"SELECT target_fqn, state, started_at, finished_at, duration_s, rows_written, error "
            f"FROM managed_mv_refreshes_v WHERE {w} ORDER BY started_at DESC LIMIT {PER_SOURCE_LIMIT}", *a)
        for r in rows:
            out.append(_run("mv", r["target_fqn"], r["target_fqn"], "refresh", r.get("state"), r.get("started_at"),
                            r.get("finished_at"), r.get("duration_s"), r.get("rows_written"), r.get("error"), None))

    if "dags_runs_v" in have:
        cols = {"started": "started_at", "target": "''", "name": "dag_name", "state": "state"}
        w, a = _where(cols, target, status, since, smap)
        rows = await ctx.db.fetch(
            f"SELECT dag_name, trigger, state, started_at, finished_at, duration_s "
            f"FROM dags_runs_v WHERE {w} ORDER BY started_at DESC LIMIT {PER_SOURCE_LIMIT}", *a)
        for r in rows:
            out.append(_run("dag", r["dag_name"], None, r.get("trigger"), r.get("state"), r.get("started_at"),
                            r.get("finished_at"), r.get("duration_s"), None, None, None))

    # External scheduled queries: tagged job:<name> but not run by the Trino Console job engine.
    w = ["NOT q.internal", "q.state IN ('FINISHED', 'FAILED')", "NOT ('feature:jobs' = ANY(q.client_tags))"]
    a = []
    if since is not None:
        w.append("coalesce(q.execution_start_time, q.create_time) >= %s")
        a.append(since)
    if status in ("succeeded", "failed"):
        w.append("q.state = %s")
        a.append("FINISHED" if status == "succeeded" else "FAILED")
    elif status:
        w.append("FALSE")
    rows = await ctx.db.fetch(
        "SELECT q.query_id, substr(t.tag, 5) AS job_name, q.state, q.output_table, q.written_rows, "
        "coalesce(q.execution_start_time, q.create_time) AS started_at, q.end_time, q.wall_s, q.failure_message "
        f"FROM query_events q CROSS JOIN LATERAL unnest(q.client_tags) AS t(tag) "
        f"WHERE left(t.tag, 4) = 'job:' AND {' AND '.join(w)} ORDER BY started_at DESC LIMIT {PER_SOURCE_LIMIT}", *a)
    for r in rows:
        if target and target not in (r["job_name"], (r.get("output_table") or "").lower()):
            continue
        out.append(_run("external", r["job_name"], r.get("output_table"), "external", r.get("state"),
                        r.get("started_at"), r.get("end_time"), r.get("wall_s"), r.get("written_rows"),
                        r.get("failure_message"), [r["query_id"]]))

    floor = datetime.min.replace(tzinfo=UTC)
    out.sort(key=lambda r: r["started_at"] or floor, reverse=True)
    return out


def _pct(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    k = (len(s) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def summarize(runs: list[dict[str, Any]], now: datetime | None = None) -> list[dict[str, Any]]:
    """Per (kind, name): last status, last success, p50/p95, 7d success rate, consecutive failures."""
    now = now or datetime.now(UTC)
    week = now - timedelta(days=7)
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in runs:
        groups.setdefault((r["kind"], r["name"]), []).append(r)
    floor = datetime.min.replace(tzinfo=UTC)
    items = []
    for (kind, name), rs in groups.items():
        rs = sorted(rs, key=lambda r: r["started_at"] or floor, reverse=True)  # newest first
        done = [r for r in rs if r["status"] in ("succeeded", "failed")]
        consecutive = 0
        for r in rs:
            if r["status"] in ("running", "queued"):
                continue
            if r["status"] != "failed":
                break
            consecutive += 1
        ok = [r for r in done if r["status"] == "succeeded"]
        wk = [r for r in done if (r["started_at"] or floor) >= week]
        durs = [r["duration_s"] for r in ok if r["duration_s"] is not None]
        recent = [r["duration_s"] for r in reversed(done[:20]) if r["duration_s"] is not None]
        last_ok = next((r for r in rs if r["status"] == "succeeded"), None)
        last_target = next((r["target_fqn"] for r in rs if r["target_fqn"]), None)
        items.append({
            "kind": kind, "name": name, "target_fqn": last_target,
            "last_status": rs[0]["status"], "last_run_at": rs[0]["started_at"],
            "last_success_at": (last_ok["ended_at"] or last_ok["started_at"]) if last_ok else None,
            "last_error": next((r["error"] for r in rs if r["status"] == "failed" and r["error"]), None),
            "p50_duration_s": statistics.median(durs) if durs else None,
            "p95_duration_s": _pct(durs, 0.95),
            "success_rate_7d": (sum(1 for r in wk if r["status"] == "succeeded") / len(wk)) if wk else None,
            "runs_7d": len(wk), "consecutive_failures": consecutive,
            "recent_durations": recent, "next_run": None,
        })
    items.sort(key=lambda i: (-i["consecutive_failures"], i["name"]))
    return items


async def jobs(ctx: Ctx, window_days: int = 30) -> list[dict[str, Any]]:
    since = datetime.now(UTC) - timedelta(days=window_days)
    items = summarize(await collect(ctx, since=since))
    if "schedules_schedules" in await available(ctx):
        rows = await ctx.db.fetch(
            "SELECT target_name, min(next_run_at) AS next_run_at FROM schedules_schedules "
            "WHERE enabled AND next_run_at IS NOT NULL GROUP BY target_name")
        nxt = {r["target_name"]: r["next_run_at"] for r in rows}
        for i in items:
            i["next_run"] = nxt.get(i["name"]) or nxt.get(i["target_fqn"] or "")
    return items
