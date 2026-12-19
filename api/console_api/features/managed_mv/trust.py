"""MV trust verdict: one answer to "can I rely on this MV right now?".

Pure decision logic (`decide`, `humanize`) plus the DB lookups that feed it (`schedule_info`, `sla_info`, `build`).
Verdicts: trustworthy (fresh, last refresh ok, next refresh known), manual (fresh but nothing will refresh it),
refreshing, stale (sources changed / overdue / SLA breached / never refreshed), failing (last refresh failed; the last
good version keeps serving).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

log = logging.getLogger("console.managed_mv.trust")

OVERDUE_GRACE_S = 180.0  # a scheduled refresh this late means the scheduler/job path is not delivering
LABELS = {
    "trustworthy": "Trustworthy",
    "manual": "Fresh (manual refresh only)",
    "refreshing": "Refreshing",
    "stale": "Stale",
    "failing": "Failing",
}


def _utc(v: Any) -> datetime | None:
    if v is None:
        return None
    if isinstance(v, str):
        try:
            v = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    return v if v.tzinfo else v.replace(tzinfo=UTC)


def humanize(seconds: float) -> str:
    """4m, 3h 12m, 2d 4h, 35s."""
    s = int(max(0, seconds))
    if s < 60:
        return f"{s}s"
    m = s // 60
    if m < 60:
        return f"{m}m"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h}h {m}m" if m else f"{h}h"
    d, h = divmod(h, 24)
    return f"{d}d {h}h" if h else f"{d}d"


def clock(t: datetime, now: datetime) -> str:
    """'06:00 UTC', or 'Mon 07:00 UTC' when more than a day away."""
    t = t.astimezone(UTC)
    if abs((t - now).total_seconds()) > 86400:
        return t.strftime("%a %H:%M UTC")
    return t.strftime("%H:%M UTC")


def _short(err: str | None, n: int = 120) -> str:
    e = " ".join((err or "unknown error").split())
    return e if len(e) <= n else e[: n - 1] + "…"


def decide(
    *, now: datetime, live_version: int, last: dict[str, Any] | None, last_ok_at: Any,
    sources_changed: bool | None, next_at: Any, sla: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compute the trust block. `last` is the latest managed_mv_refreshes row (any state)."""
    ok_at = _utc(last_ok_at)
    nxt = _utc(next_at)
    age = (now - ok_at).total_seconds() if ok_at else None
    last_state = (last or {}).get("state")
    reasons: list[str] = []
    serving = f"v{live_version}" if live_version else None

    in_s = (nxt - now).total_seconds() if nxt else None
    overdue = nxt is not None and in_s is not None and in_s < -OVERDUE_GRACE_S
    nxt_txt = f"next refresh {clock(nxt, now)} in {humanize(in_s)}" if nxt and in_s is not None and in_s >= 0 else None
    sla_state = (sla or {}).get("state")
    sla_txt = {"ok": "SLA ok", "at_risk": "SLA at risk", "breached": "SLA breached"}.get(str(sla_state))
    refreshed_txt = f"refreshed {humanize(age)} ago" if age is not None else "never refreshed"

    if last_state == "running":
        verdict = "refreshing"
        reasons.append("a refresh is running now")
        summary = f"Refreshing now, serving {serving or 'nothing yet'} ({refreshed_txt})"
    elif last_state == "failed":
        verdict = "failing"
        fin = _utc((last or {}).get("finished_at"))
        when = f" {humanize((now - fin).total_seconds())} ago" if fin else ""
        reasons.append(f"last refresh failed{when}: {_short((last or {}).get('error'))}")
        keep = f"still serving {serving} (last good)" if serving else "no good version to serve"
        retry = f"; {nxt_txt}" if nxt_txt else "; no retry scheduled"
        summary = f"Failing: last refresh failed{when} ({_short((last or {}).get('error'), 80)}), {keep}{retry}"
    else:
        if not live_version or ok_at is None:
            reasons.append("never refreshed")
        if sources_changed:
            reasons.append("source tables changed since the last refresh")
        if overdue:
            reasons.append(f"scheduled refresh is {humanize(-(in_s or 0))} overdue")
        if sla_state == "breached":
            reasons.append("freshness SLA breached")
        if reasons:
            verdict = "stale"
            pending = nxt_txt.replace("next refresh", "refresh pending", 1) if nxt_txt else "no refresh scheduled"
            summary = f"Stale: {'; '.join(reasons)}; {pending}"
            if ok_at is not None:
                summary += f" (last {refreshed_txt})"
        elif nxt is None:
            verdict = "manual"
            reasons.append("no enabled schedule or DAG will refresh it")
            summary = f"Fresh, {refreshed_txt}, no refresh scheduled (manual only)"
        else:
            verdict = "trustworthy"
            if sources_changed is None:
                reasons.append("source snapshots not checked")
            # nxt_txt is None inside the overdue grace window (the fire time just passed): the refresh is due now.
            summary = f"Fresh, {refreshed_txt}, {nxt_txt or 'next refresh due now'}"
            if sla_txt:
                summary += f", {sla_txt}"
    return {
        "verdict": verdict,
        "label": LABELS[verdict],
        "summary": summary,
        "reasons": reasons,
        "age_s": age,
        "last_refreshed_at": ok_at,
        "last_refresh_state": last_state,
        "serving_version": live_version or None,
        "sources_changed": sources_changed,
        "next_refresh_at": nxt,
        "next_refresh_in_s": in_s,
        "overdue": overdue,
        "sla": sla,
        "sla_state": sla_state,
    }


# ------------------------------------------------------------------ lookups
async def schedule_info(ctx: Any, d: dict[str, Any]) -> dict[str, Any] | None:
    """Earliest next run among the MV's own enabled schedules and enabled schedules of DAGs containing its job."""
    cands: list[dict[str, Any]] = []
    try:
        rows = await ctx.db.fetch(
            "SELECT id, name, cron, timezone, next_run_at FROM schedules_schedules "
            "WHERE target_type = 'mv' AND target_id = %s AND enabled AND next_run_at IS NOT NULL",
            str(d["id"]),
        )
        cands += [{"type": "mv", "schedule_id": str(r["id"]), "name": r["name"], "cron": r["cron"],
                   "timezone": r["timezone"], "next_run_at": r["next_run_at"]} for r in rows]
    except Exception:
        log.debug("schedules lookup failed for mv %s", d["id"], exc_info=True)
    if d.get("job_id") is not None:
        try:
            rows = await ctx.db.fetch(
                "SELECT s.id, s.name, s.cron, s.timezone, s.next_run_at, g.name AS dag_name "
                "FROM schedules_schedules s JOIN dags_dags g ON g.id::text = s.target_id "
                "JOIN dags_versions v ON v.dag_id = g.id AND v.version = g.current_version "
                "WHERE s.target_type = 'dag' AND s.enabled AND s.next_run_at IS NOT NULL "
                "AND jsonb_typeof(v.nodes) = 'array' AND EXISTS ("
                "  SELECT 1 FROM jsonb_array_elements(v.nodes) n WHERE n->>'job_id' = %s)",
                str(d["job_id"]),
            )
            cands += [{"type": "dag", "schedule_id": str(r["id"]), "name": r["name"], "dag": r["dag_name"],
                       "cron": r["cron"], "timezone": r["timezone"], "next_run_at": r["next_run_at"]} for r in rows]
        except Exception:
            log.debug("dag schedule lookup failed for mv %s", d["id"], exc_info=True)
    return min(cands, key=lambda c: c["next_run_at"]) if cands else None


async def sla_info(ctx: Any, fqn: str) -> dict[str, Any] | None:
    try:
        r = await ctx.db.fetchrow(
            "SELECT state, kind, due_at, max_age_minutes, deadline_time, tz FROM freshness_sla_status_v "
            "WHERE fqn = %s AND enabled", fqn,
        )
    except Exception:
        return None
    if not r:
        return None
    return {"state": r["state"], "kind": r["kind"], "due_at": r["due_at"],
            "max_age_minutes": r["max_age_minutes"],
            "deadline_time": str(r["deadline_time"]) if r["deadline_time"] else None, "tz": r["tz"]}


async def build(
    ctx: Any, d: dict[str, Any], fqn: str, last: dict[str, Any] | None, last_ok_at: Any,
    sources_changed: bool | None, now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    sched = await schedule_info(ctx, d)
    sla = await sla_info(ctx, fqn)
    out = decide(
        now=now, live_version=int(d.get("live_version") or 0), last=last, last_ok_at=last_ok_at,
        sources_changed=sources_changed, next_at=sched["next_run_at"] if sched else None, sla=sla,
    )
    out["next_refresh_source"] = (
        {k: v for k, v in sched.items() if k != "next_run_at"} if sched else None
    )
    return out
