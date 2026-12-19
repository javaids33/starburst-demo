"""Hourly evaluation of cost alert rules.

Kinds (rule.threshold meaning in brackets):
- daily_spike          projected cost today > [multiple] x median daily cost of the trailing 14 full days
- daily_budget         cost today > [USD]
- query_cost           any query finished in the last hour with cost > [USD]
- monthly_budget_pct   team month-to-date cost >= [percent] of its monthly budget (chargeback_budget_alerts)

Idempotent: one alert per (rule, day, scope_value) (unique index + ON CONFLICT DO NOTHING). Only a newly inserted
alert opens an incident, with dedup key 'cost:<rule_id>:<day>:<scope_value>', so repeated passes never bump counts.
"""

from __future__ import annotations

import logging
import statistics
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from .store import list_rules

log = logging.getLogger("console.cost_alerts")

TRAILING_DAYS = 14
QUERY_LOOKBACK = timedelta(hours=1)
MIN_ELAPSED_S = 3600.0  # projecting from the first minutes of a day extrapolates noise; floor the elapsed time at 1h
SUBJECT_SQL = {
    "cluster": "''",
    "user": "coalesce(c.user_name, 'unknown')",
    "team": "coalesce(t.team, 'Unassigned')",
}


@dataclass
class Candidate:
    day: date
    scope_value: str
    observed: float
    threshold: float
    title: str
    severity: str = "warning"
    detail: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------- pure decisions


def projected_today(spend_so_far: float, now: datetime) -> float:
    """Linear extrapolation of today's spend to a full UTC day."""
    start = datetime.combine(now.date(), time(), UTC)
    elapsed = max((now - start).total_seconds(), MIN_ELAPSED_S)
    return spend_so_far * 86400.0 / elapsed


def spike_decision(
    today_spend: float, history: list[float], now: datetime, multiple: float
) -> tuple[float, float, bool]:
    """Returns (projected, median, fires). A zero median never fires (no baseline)."""
    median = statistics.median(history) if history else 0.0
    projected = projected_today(today_spend, now)
    return projected, median, median > 0 and projected > multiple * median


def budget_decision(spend: float, budget: float) -> bool:
    return spend > budget


def query_decision(cost: float, threshold: float) -> bool:
    return cost > threshold


def budget_pct_decision(pct: float, threshold: float) -> bool:
    return pct >= threshold


# ---------------------------------------------------------------- data access


async def _daily_costs(db: Any, scope: str, scope_value: str, start: date, end: date) -> dict[str, dict[date, float]]:
    """{subject: {day: cost_usd}} for days in [start, end). Team scope reads chargeback_team_daily."""
    if scope == "team":
        sql = "SELECT team AS subject, day, cost_usd AS cost FROM chargeback_team_daily WHERE day >= %s AND day < %s"
        args: list[Any] = [start, end]
        if scope_value:
            sql += " AND team = %s"
            args.append(scope_value)
    else:
        subject = SUBJECT_SQL[scope].replace("c.", "")
        sql = (
            f"SELECT {subject} AS subject, (end_time AT TIME ZONE 'UTC')::date AS day, "
            "coalesce(sum(cost_total_usd), 0)::double precision AS cost FROM cost_model_query "
            "WHERE end_time >= %s AND end_time < %s"
        )
        args = [datetime.combine(start, time(), UTC), datetime.combine(end, time(), UTC)]
        if scope == "user" and scope_value:
            sql += " AND coalesce(user_name, 'unknown') = %s"
            args.append(scope_value)
        sql += " GROUP BY 1, 2"
    out: dict[str, dict[date, float]] = {}
    for r in await db.fetch(sql, *args):
        out.setdefault(str(r["subject"]), {})[r["day"]] = float(r["cost"] or 0.0)
    return out


def _label(scope: str, subject: str) -> str:
    return "cluster" if scope == "cluster" else f"{scope} {subject}"


async def _candidates_daily_spike(db: Any, rule: dict[str, Any], now: datetime) -> list[Candidate]:
    today = now.date()
    daily = await _daily_costs(
        db, rule["scope"], rule["scope_value"], today - timedelta(days=TRAILING_DAYS), today + timedelta(days=1)
    )
    history_days = [today - timedelta(days=i) for i in range(TRAILING_DAYS, 0, -1)]
    multiple = float(rule["threshold"])
    out = []
    for subject, byday in daily.items():
        history = [byday.get(d, 0.0) for d in history_days]
        projected, median, fires = spike_decision(byday.get(today, 0.0), history, now, multiple)
        if fires:
            out.append(Candidate(
                day=today, scope_value=subject if rule["scope"] != "cluster" else "", observed=projected,
                threshold=multiple * median, severity="warning",
                title=f"Cost spike on {_label(rule['scope'], subject)}: projected ${projected:,.2f} today "
                      f"(>{multiple:g}x the 14-day median of ${median:,.2f})",
                detail={"projected_usd": projected, "median_usd": median, "multiple": multiple},
            ))  # fmt: skip
    return out


async def _candidates_daily_budget(db: Any, rule: dict[str, Any], now: datetime) -> list[Candidate]:
    today = now.date()
    daily = await _daily_costs(db, rule["scope"], rule["scope_value"], today, today + timedelta(days=1))
    budget = float(rule["threshold"])
    out = []
    for subject, byday in daily.items():
        spend = byday.get(today, 0.0)
        if budget_decision(spend, budget):
            out.append(Candidate(
                day=today, scope_value=subject if rule["scope"] != "cluster" else "", observed=spend,
                threshold=budget, severity="warning",
                title=f"Daily budget of ${budget:,.2f} exceeded on {_label(rule['scope'], subject)}: "
                      f"${spend:,.2f} today",
                detail={"spend_usd": spend, "budget_usd": budget},
            ))  # fmt: skip
    return out


async def _candidates_query_cost(db: Any, rule: dict[str, Any], now: datetime) -> list[Candidate]:
    scope, value, threshold = rule["scope"], rule["scope_value"], float(rule["threshold"])
    sql = (
        f"SELECT c.query_id, {SUBJECT_SQL[scope]} AS subject, c.user_name, c.cost_total_usd AS cost, c.end_time "
        "FROM cost_model_query c LEFT JOIN chargeback_query_team t ON t.query_id = c.query_id "
        "WHERE c.end_time >= %s AND c.cost_total_usd > %s"
    )
    rows = await db.fetch(sql, now - QUERY_LOOKBACK, threshold)
    best: dict[tuple[str, date], dict[str, Any]] = {}
    for r in rows:
        subject = str(r["subject"])
        if value and subject != value:
            continue
        if not query_decision(float(r["cost"]), threshold) or r["end_time"] is None:
            continue
        key = (subject, r["end_time"].astimezone(UTC).date())
        if key not in best or float(r["cost"]) > float(best[key]["cost"]):
            best[key] = r
    out = []
    for (subject, day), r in best.items():
        cost = float(r["cost"])
        out.append(Candidate(
            day=day, scope_value=subject if scope != "cluster" else "", observed=cost, threshold=threshold,
            severity="warning",
            title=f"Expensive query on {_label(scope, subject)}: ${cost:,.2f} (limit ${threshold:,.2f})",
            detail={"query_id": r["query_id"], "user": r["user_name"], "cost_usd": cost},
        ))  # fmt: skip
    return out


async def _candidates_monthly_pct(db: Any, rule: dict[str, Any], now: datetime) -> list[Candidate]:
    threshold = float(rule["threshold"])
    sql = "SELECT team, period, cost_usd, budget, pct FROM chargeback_budget_alerts"
    args: list[Any] = []
    if rule["scope_value"]:
        sql += " WHERE team = %s"
        args.append(rule["scope_value"])
    out = []
    for r in await db.fetch(sql, *args):
        pct = float(r["pct"] or 0.0)
        if not budget_pct_decision(pct, threshold):
            continue
        team = str(r["team"])
        out.append(Candidate(
            day=now.date(), scope_value=team, observed=pct, threshold=threshold,
            severity="critical" if pct >= 100 else "warning",
            title=f"Team {team} at {pct:,.0f}% of its ${float(r['budget'] or 0):,.2f} monthly budget",
            detail={
                "period": r["period"],
                "cost_usd": float(r["cost_usd"] or 0),
                "budget_usd": float(r["budget"] or 0),
            },
        ))  # fmt: skip
    return out


CANDIDATES = {
    "daily_spike": _candidates_daily_spike,
    "daily_budget": _candidates_daily_budget,
    "query_cost": _candidates_query_cost,
    "monthly_budget_pct": _candidates_monthly_pct,
}


# ---------------------------------------------------------------- recording


async def record(ctx: Any, rule: dict[str, Any], cand: Candidate) -> bool:
    """Insert the alert once; only a new alert opens an incident. Returns True when newly recorded."""
    row = await ctx.db.fetchrow(
        "INSERT INTO cost_alerts_alerts (rule_id, day, scope_value, observed, threshold) VALUES (%s, %s, %s, %s, %s) "
        "ON CONFLICT (rule_id, day, scope_value) DO NOTHING RETURNING id",
        rule["id"], cand.day, cand.scope_value, cand.observed, cand.threshold,
    )  # fmt: skip
    if row is None:
        return False
    svc = ctx.registry.service("incidents")
    if svc is not None:
        try:
            await svc.open(
                "cost",
                cand.title,
                cand.severity,
                fqn=None,
                detail={
                    "alert_id": row["id"],
                    "rule_id": rule["id"],
                    "kind": rule["kind"],
                    "scope": rule["scope"],
                    "scope_value": cand.scope_value,
                    "day": cand.day.isoformat(),
                    "observed": cand.observed,
                    "threshold": cand.threshold,
                    **cand.detail,
                },  # fmt: skip
                dedup_key=f"cost:{rule['id']}:{cand.day.isoformat()}:{cand.scope_value}",
                source_feature="cost_alerts",
            )
        except Exception:
            log.exception("incident open failed for cost alert %s", row["id"])
    return True


async def evaluate(ctx: Any, now: datetime | None = None) -> dict[str, int]:
    """One pass over all enabled rules. Returns {"rules": evaluated, "alerts": newly recorded}."""
    now = now or datetime.now(UTC)
    rules = await list_rules(ctx.db, enabled_only=True)
    fired = 0
    for rule in rules:
        fn = CANDIDATES.get(rule["kind"])
        if fn is None:
            continue
        for cand in await fn(ctx.db, rule, now):
            if await record(ctx, rule, cand):
                fired += 1
    return {"rules": len(rules), "alerts": fired}
