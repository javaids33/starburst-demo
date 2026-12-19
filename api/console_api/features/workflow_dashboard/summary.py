"""Orchestration overview for GET /summary. Read-only: reads jobs_runs_v, dags_runs_v, dags_node_runs_v,
query_events_completed (internal rows excluded), and optionally schedules_fires_v and cost_model_query_v.

Every SQL statement carries a `-- wd:<panel>` tag so tests can script them. Workflow cost/CPU is joined by
client tag: a job run owns queries tagged `run:<job run id>`; a DAG run owns queries tagged `dagrun:<dag run id>`
or `run:<dag run id>` (node job queries carry the dagrun tag, so DAG totals include their node jobs).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from console_api.core.timeparse import parse_since

MAX_WINDOW_DAYS = 31
TOP_N = 10
STATS_LIMIT = 50
HELD_LIMIT = 50
WORKFLOW_LIMIT = 50
MISS_LIMIT = 20

JOB_RUN_STATES = ("queued", "running", "succeeded", "failed", "cancelled")
DAG_RUN_STATES = ("running", "succeeded", "failed", "held", "cancelled")

PRESENCE_SQL = (
    "-- wd:presence\n"
    "SELECT to_regclass('schedules_fires_v') IS NOT NULL AS schedules, "
    "to_regclass('cost_model_query_v') IS NOT NULL AS cost"
)

HOURLY_SQL = (
    "-- wd:hourly\n"
    "SELECT date_trunc('hour', t.ts) AS bucket, t.kind, t.state, count(*) AS runs FROM ("
    " SELECT 'job' AS kind, state, COALESCE(started_at, queued_at) AS ts FROM jobs_runs_v"
    "  WHERE COALESCE(started_at, queued_at) >= %s"
    " UNION ALL"
    " SELECT 'dag' AS kind, state, started_at AS ts FROM dags_runs_v WHERE started_at >= %s"
    ") t GROUP BY 1, 2, 3 ORDER BY 1"
)

JOB_STATS_SQL = (
    "-- wd:job_stats\n"
    "SELECT job_id::text AS job_id, job_name, count(*) AS runs, "
    "count(*) FILTER (WHERE state = 'failed') AS failed, "
    "percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_s) "
    "  FILTER (WHERE state IN ('succeeded', 'failed')) AS p50_s, "
    "percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_s) "
    "  FILTER (WHERE state IN ('succeeded', 'failed')) AS p95_s, "
    "(array_agg(error ORDER BY finished_at DESC NULLS LAST) FILTER (WHERE state = 'failed'))[1] AS last_error, "
    "max(finished_at) FILTER (WHERE state = 'failed') AS last_failed_at "
    "FROM jobs_runs_v WHERE COALESCE(started_at, queued_at) >= %s "
    f"GROUP BY job_id, job_name ORDER BY failed DESC, runs DESC, job_name LIMIT {STATS_LIMIT}"
)

HELD_WORKFLOWS_SQL = (
    "-- wd:held_workflows\n"
    "SELECT dag_id::text AS dag_id, dag_name, count(*) AS held_runs, sum(held_nodes)::int AS held_nodes, "
    "max(started_at) AS last_started_at, (array_agg(run_id::text ORDER BY started_at DESC))[1] AS latest_run_id "
    "FROM dags_runs_v WHERE started_at >= %s AND (state = 'held' OR held_nodes > 0) "
    f"GROUP BY dag_id, dag_name ORDER BY held_nodes DESC, dag_name LIMIT {TOP_N}"
)

HELD_NODES_SQL = (
    "-- wd:held_nodes\n"
    "SELECT n.run_id::text AS run_id, n.dag_id::text AS dag_id, n.dag_name, n.node_key, n.job_name, "
    "n.hold_reason, n.started_at, r.started_at AS run_started_at "
    "FROM dags_node_runs_v n JOIN dags_runs_v r ON r.run_id = n.run_id "
    f"WHERE n.state = 'held' AND r.started_at >= %s ORDER BY r.started_at DESC, n.node_key LIMIT {HELD_LIMIT}"
)

SCHEDULE_MISSES_SQL = (
    "-- wd:schedule_misses\n"
    "SELECT schedule_id::text AS schedule_id, schedule_name, target_type, target_name, count(*) AS misses, "
    "max(scheduled_for) AS last_scheduled_for "
    "FROM schedules_fires_v WHERE state = 'skipped' AND scheduled_for >= %s "
    "GROUP BY schedule_id, schedule_name, target_type, target_name "
    f"ORDER BY misses DESC, schedule_name LIMIT {MISS_LIMIT}"
)


def _workflow_costs_sql(cost: bool) -> str:
    """Per-workflow rollup: one SELECT for jobs (tag run:<job run>) and one for DAGs (tag dagrun:/run:<dag run>).

    Each part takes one window argument (run start >= since). The lateral subquery returns one row per query
    that carries the run's tag, so each query is counted once per run it belongs to.
    """
    cost_col = ", cm.cost_total_usd AS cost_usd" if cost else ", NULL::double precision AS cost_usd"
    cost_join = "LEFT JOIN cost_model_query_v cm ON cm.query_id = q.query_id" if cost else ""
    lateral = (
        "LEFT JOIN LATERAL ("
        f"SELECT q.query_id, q.cpu_s, q.physical_input_bytes, q.written_bytes{cost_col} "
        f"FROM query_events_completed q {cost_join} WHERE NOT q.internal AND {{match}}"
        ") c ON true"
    )
    agg = (
        "count(c.query_id) AS queries, coalesce(sum(c.cpu_s), 0) AS cpu_s, "
        "coalesce(sum(c.physical_input_bytes), 0) AS physical_input_bytes, "
        "coalesce(sum(c.written_bytes), 0) AS written_bytes, sum(c.cost_usd) AS cost_usd"
    )
    jobs = (
        "SELECT 'job' AS kind, r.job_id::text AS id, r.job_name AS name, "
        "count(DISTINCT r.run_id) AS runs, count(DISTINCT r.run_id) FILTER (WHERE r.state = 'failed') AS failed, "
        f"{agg} FROM jobs_runs_v r "
        + lateral.format(match="q.client_tags @> ARRAY['run:' || r.run_id::text]")
        + " WHERE COALESCE(r.started_at, r.queued_at) >= %s GROUP BY r.job_id, r.job_name"
    )
    dags = (
        "SELECT 'dag' AS kind, r.dag_id::text AS id, r.dag_name AS name, "
        "count(DISTINCT r.run_id) AS runs, count(DISTINCT r.run_id) FILTER (WHERE r.state = 'failed') AS failed, "
        f"{agg} FROM dags_runs_v r "
        + lateral.format(match="q.client_tags && ARRAY['dagrun:' || r.run_id::text, 'run:' || r.run_id::text]")
        + " WHERE r.started_at >= %s GROUP BY r.dag_id, r.dag_name"
    )
    return (
        "-- wd:cost_workflows\n"
        f"SELECT * FROM (({jobs}) UNION ALL ({dags})) w "
        f"ORDER BY cpu_s DESC NULLS LAST, name LIMIT {WORKFLOW_LIMIT}"
    )


def _iso(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.isoformat()
    return str(v)


def _float(v: Any) -> float | None:
    return None if v is None else float(v)


def _hour_floor(dt: datetime) -> datetime:
    return dt.replace(minute=0, second=0, microsecond=0)


def _utc(v: datetime) -> datetime:
    return v.replace(tzinfo=UTC) if v.tzinfo is None else v


def _hourly(rows: list[dict[str, Any]], start: datetime, end: datetime) -> list[dict[str, Any]]:
    """Gap-filled hourly buckets (inclusive); each bucket holds combined job+DAG run counts by state."""
    by_bucket: dict[datetime, dict[str, int]] = {}
    for r in rows:
        counts = by_bucket.setdefault(_utc(r["bucket"]), {})
        state = str(r["state"])
        counts[state] = counts.get(state, 0) + int(r["runs"])
    out: list[dict[str, Any]] = []
    cur = _hour_floor(start)
    last = _hour_floor(end)
    while cur <= last:
        counts = by_bucket.get(cur, {})
        out.append({"bucket": cur.isoformat(), "total": sum(counts.values()), "by_state": counts})
        cur += timedelta(hours=1)
    return out


def _parse_window(window: str, now: datetime) -> datetime:
    try:
        start = parse_since(window, now=now)
    except OverflowError as e:
        raise ValueError(f"invalid window {window!r}") from e
    if start > now or now - start > timedelta(days=MAX_WINDOW_DAYS):
        raise ValueError(f"invalid window {window!r}")
    return start


async def build_summary(ctx: Any, window: str, now: datetime | None = None) -> dict[str, Any]:
    """Raises ValueError for an unparseable or too-long window."""
    now = now or datetime.now(UTC)
    start = _parse_window(window, now)
    db = ctx.db

    presence = (await db.fetch(PRESENCE_SQL)) or [{}]
    has_schedules = bool(presence[0].get("schedules"))
    has_cost = bool(presence[0].get("cost"))

    hourly_rows = await db.fetch(HOURLY_SQL, start, start)
    job_stats = await db.fetch(JOB_STATS_SQL, start)
    held_wf = await db.fetch(HELD_WORKFLOWS_SQL, start)
    held_nodes = await db.fetch(HELD_NODES_SQL, start)
    misses = await db.fetch(SCHEDULE_MISSES_SQL, start) if has_schedules else []
    costs = await db.fetch(_workflow_costs_sql(has_cost), start, start)

    by_kind: dict[str, dict[str, Any]] = {"jobs": {"runs": 0, "by_state": {}}, "dags": {"runs": 0, "by_state": {}}}
    totals_state: dict[str, int] = {}
    for r in hourly_rows:
        kind = "jobs" if r["kind"] == "job" else "dags"
        n = int(r["runs"])
        state = str(r["state"])
        by_kind[kind]["runs"] += n
        by_kind[kind]["by_state"][state] = by_kind[kind]["by_state"].get(state, 0) + n
        totals_state[state] = totals_state.get(state, 0) + n

    total = sum(totals_state.values())
    failed = totals_state.get("failed", 0)

    failing = [
        {
            "job_id": r["job_id"],
            "job_name": r["job_name"],
            "runs": int(r["runs"]),
            "failed": int(r["failed"]),
            "last_error": r["last_error"],
            "last_failed_at": _iso(r["last_failed_at"]),
        }
        for r in job_stats
        if int(r["failed"] or 0) > 0
    ][:TOP_N]

    durations = sorted(
        (
            {
                "job_id": r["job_id"],
                "job_name": r["job_name"],
                "runs": int(r["runs"]),
                "p50_s": _float(r["p50_s"]),
                "p95_s": _float(r["p95_s"]),
            }
            for r in job_stats
            if r["p50_s"] is not None
        ),
        key=lambda d: (-d["runs"], d["job_name"]),
    )[:TOP_N]

    workflows = [
        {
            "kind": r["kind"],
            "id": r["id"],
            "name": r["name"],
            "runs": int(r["runs"]),
            "failed": int(r["failed"] or 0),
            "queries": int(r["queries"] or 0),
            "cpu_s": float(r["cpu_s"] or 0),
            "physical_input_bytes": int(r["physical_input_bytes"] or 0),
            "written_bytes": int(r["written_bytes"] or 0),
            "cost_usd": _float(r["cost_usd"]),
        }
        for r in costs
    ]

    return {
        "window": window,
        "from": start.isoformat(),
        "to": now.isoformat(),
        "totals": {
            "runs": total,
            "by_state": totals_state,
            "failed": failed,
            "failure_rate": (failed / total) if total else None,
            "held": totals_state.get("held", 0),
        },
        "by_kind": by_kind,
        "hourly": _hourly(hourly_rows, start, now),
        "failing_jobs": failing,
        "job_durations": durations,
        "held_workflows": [
            {
                "dag_id": r["dag_id"],
                "dag_name": r["dag_name"],
                "held_runs": int(r["held_runs"]),
                "held_nodes": int(r["held_nodes"] or 0),
                "last_started_at": _iso(r["last_started_at"]),
                "latest_run_id": r["latest_run_id"],
            }
            for r in held_wf
        ],
        "held_nodes": [
            {
                "run_id": r["run_id"],
                "dag_id": r["dag_id"],
                "dag_name": r["dag_name"],
                "node_key": r["node_key"],
                "job_name": r["job_name"],
                "hold_reason": r["hold_reason"],
                "started_at": _iso(r["started_at"]),
                "run_started_at": _iso(r["run_started_at"]),
            }
            for r in held_nodes
        ],
        "schedule_misses": {
            "available": has_schedules,
            "items": [
                {
                    "schedule_id": r["schedule_id"],
                    "schedule_name": r["schedule_name"],
                    "target_type": r["target_type"],
                    "target_name": r["target_name"],
                    "misses": int(r["misses"]),
                    "last_scheduled_for": _iso(r["last_scheduled_for"]),
                }
                for r in misses
            ],
        },
        "cost_available": has_cost,
        "workflows": workflows,
    }
