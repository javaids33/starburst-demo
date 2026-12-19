"""Pure misfire planning: which occurrences fire, which are skipped, and when the next one is."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .cronutil import next_after

GRACE = timedelta(seconds=45)  # an occurrence older than this when we see it is a misfire
MAX_CATCHUP = 1000


@dataclass
class Plan:
    fire_for: datetime | None
    fire_reason: str | None
    skipped_for: datetime | None
    skipped_reason: str | None
    next_run_at: datetime


def plan_due(cron: str, tz: str, next_run_at: datetime, now: datetime, policy: str) -> Plan:
    """Decide what to do with a schedule whose `next_run_at <= now`.

    On-time occurrences (age <= GRACE) fire. Older ones are misfires: policy 'skip' records one skipped fire;
    'run_once' fires a single catch-up run (only when nothing on time fires already).
    """
    occ: list[datetime] = []
    t = next_run_at
    while t <= now and len(occ) < MAX_CATCHUP:
        occ.append(t)
        t = next_after(cron, tz, t)
    if t <= now:  # catch-up cap hit: jump straight to the first future occurrence
        t = next_after(cron, tz, now)
    on_time = [o for o in occ if now - o <= GRACE]
    missed = [o for o in occ if now - o > GRACE]
    plan = Plan(None, None, None, None, t)
    if on_time:
        plan.fire_for = on_time[-1]
        if missed and policy == "run_once":
            plan.fire_reason = f"misfire run_once: {len(missed)} earlier occurrence(s) collapsed"
    if missed:
        if policy == "run_once":
            if not on_time:
                plan.fire_for = missed[-1]
                plan.fire_reason = f"misfire run_once: {len(missed)} missed occurrence(s) collapsed into one run"
        else:
            plan.skipped_for = missed[0]
            plan.skipped_reason = f"misfire: {len(missed)} missed occurrence(s) skipped"
    return plan
