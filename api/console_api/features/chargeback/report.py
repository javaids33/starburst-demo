"""Pure report math (idle allocation, shares, budgets, CSV) plus the aggregation query."""

from __future__ import annotations

import csv
import io
import re
from datetime import UTC, datetime
from typing import Any

IDLE_KEY = "Unallocated capacity"
PERIOD_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
GROUP_BYS = ("team", "team,user", "team,workload_type", "team,catalog")
CSV_COLS = ["key", "queries", "cpu_s", "scan_bytes", "cost_usd", "share_pct", "budget_used_pct"]


def period_bounds(period: str) -> tuple[datetime, datetime]:
    m = PERIOD_RE.match(period or "")
    if not m:
        raise ValueError("period must be YYYY-MM")
    y, mo = int(m.group(1)), int(m.group(2))
    start = datetime(y, mo, 1, tzinfo=UTC)
    end = datetime(y + (mo == 12), 1 if mo == 12 else mo + 1, 1, tzinfo=UTC)
    return start, end


def current_period(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m")


INTERNAL_TEAM_RE = re.compile(r"^(platform|acceptance([-_].*)?|accept_.*)$", re.IGNORECASE)


def is_internal_team(team: str | None) -> bool:
    """True for platform/acceptance-test teams and accept_* fixtures, which are not real client teams."""
    return bool(team) and INTERNAL_TEAM_RE.match(team or "") is not None


def split_internal(agg: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """(visible rows, {"teams": [...], "cost_usd": float, "queries": int}) for the hidden internal rows."""
    keep = [r for r in agg if not is_internal_team(r["team"])]
    gone = [r for r in agg if is_internal_team(r["team"])]
    hidden = {
        "teams": sorted({r["team"] for r in gone}),
        "cost_usd": sum(_f(r["cost_usd"]) for r in gone),
        "queries": sum(int(r["queries"] or 0) for r in gone),
    }
    return keep, hidden


def _f(v: Any) -> float:
    return float(v) if v is not None else 0.0


def build_report(
    agg: list[dict[str, Any]],
    *,
    cluster: float,
    allocate_idle: bool,
    budgets: dict[str, float] | None = None,
    group_by: str = "team",
) -> dict[str, Any]:
    """agg rows: {team, sub, queries, cpu_s, scan_bytes, cost_usd}. Returns {rows, totals}."""
    budgets = budgets or {}
    direct = sum(_f(r["cost_usd"]) for r in agg)
    idle = max(0.0, cluster - direct)
    spread = allocate_idle and idle > 0 and direct > 0
    rows: list[dict[str, Any]] = []
    for r in agg:
        cost = _f(r["cost_usd"])
        extra = idle * cost / direct if spread else 0.0
        sub = r.get("sub")
        rows.append(
            {
                "key": f"{r['team']} / {sub}" if sub is not None else r["team"],
                "team": r["team"],
                "sub": sub,
                "queries": int(r["queries"] or 0),
                "cpu_s": _f(r["cpu_s"]),
                "scan_bytes": _f(r["scan_bytes"]),
                "cost_usd": cost + extra,
                "idle_usd": extra,
            }
        )
    if not spread and idle > 0:
        rows.append(
            {"key": IDLE_KEY, "team": IDLE_KEY, "sub": None, "queries": 0, "cpu_s": 0.0, "scan_bytes": 0.0,
             "cost_usd": idle, "idle_usd": 0.0}
        )  # fmt: skip
    total = sum(r["cost_usd"] for r in rows)
    team_cost: dict[str, float] = {}
    for r in rows:
        team_cost[r["team"]] = team_cost.get(r["team"], 0.0) + r["cost_usd"]
    for r in rows:
        r["share_pct"] = r["cost_usd"] / total * 100 if total > 0 else 0.0
        b = budgets.get(r["team"])
        r["budget_used_pct"] = team_cost[r["team"]] / b * 100 if b and b > 0 and r["team"] != IDLE_KEY else None
    rows.sort(key=lambda r: (-r["cost_usd"], r["key"]))
    return {
        "rows": rows,
        "totals": {"allocated": direct + (idle if spread else 0.0), "idle": idle, "cluster": max(cluster, direct)},
        "group_by": group_by,
        "allocate_idle": allocate_idle,
    }


def to_csv(report: dict[str, Any]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLS)
    for r in report["rows"]:
        budget = "" if r["budget_used_pct"] is None else f"{r['budget_used_pct']:.4f}"
        w.writerow(
            [r["key"], r["queries"], round(r["cpu_s"], 3), int(r["scan_bytes"]), f"{r['cost_usd']:.6f}",
             f"{r['share_pct']:.4f}", budget]
        )  # fmt: skip
    return buf.getvalue()


SUBS = {
    "team": "NULL::text",
    "user": "coalesce(c.user_name, 'unknown')",
    "workload_type": "coalesce(w.workload_type, 'unknown')",
    "catalog": "coalesce(c.catalogs[1], 'unknown')",
}


async def aggregate(
    db: Any, start: datetime, end: datetime, group_by: str, team: str | None = None
) -> list[dict[str, Any]]:
    sub = group_by.split(",", 1)[1] if "," in group_by else "team"
    join = ""
    if sub == "workload_type":
        if await db.fetchval("SELECT to_regclass('workload_classifier_v') IS NOT NULL"):
            join = "LEFT JOIN workload_classifier_v w ON w.query_id = c.query_id"
        else:
            join = "LEFT JOIN (SELECT NULL::text AS query_id, NULL::text AS workload_type) w ON false"
    args: list[Any] = [start, end]
    where = "c.end_time >= %s AND c.end_time < %s"
    if team is not None:
        where += " AND coalesce(t.team, 'Unassigned') = %s"
        args.append(team)
    return await db.fetch(
        f"SELECT coalesce(t.team, 'Unassigned') AS team, {SUBS[sub]} AS sub, count(*)::bigint AS queries, "
        "coalesce(sum(e.cpu_s), 0)::double precision AS cpu_s, "
        "coalesce(sum(e.physical_input_bytes), 0)::double precision AS scan_bytes, "
        "coalesce(sum(c.cost_total_usd), 0)::double precision AS cost_usd "
        "FROM cost_model_query c LEFT JOIN chargeback_query_team t ON t.query_id = c.query_id "
        f"LEFT JOIN query_events e ON e.query_id = c.query_id {join} WHERE {where} GROUP BY 1, 2 ORDER BY 6 DESC, 1, 2",
        *args,
    )
