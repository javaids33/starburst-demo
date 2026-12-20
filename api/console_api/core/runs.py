"""run.finished: the single completion signal for every run engine and schedule_target.

Every engine (jobs, dags, managed_mv, quality_checks, repl_jobs, repl_cdc) and every schedule_target calls
`await runs.finish(ctx, ...)` exactly once per run_id it created. Duplicate calls for the same
(target_type, run_id) are ignored with a warning.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from collections.abc import Iterable
from datetime import datetime
from typing import Any

log = logging.getLogger("console.runs")

TOPIC = "run.finished"
STATES = frozenset({"succeeded", "failed", "cancelled"})
_SEEN_MAX = 50000


def _iso(v: Any) -> Any:
    return v.isoformat() if isinstance(v, datetime) else v


def _seen(bus: Any) -> OrderedDict[tuple[str, str], None]:
    seen = getattr(bus, "_runs_finished_seen", None)
    if seen is None:
        seen = OrderedDict()
        bus._runs_finished_seen = seen
    return seen


async def finish(
    ctx: Any,
    *,
    target_type: str,
    target_id: Any,
    target_name: str | None,
    run_id: Any,
    state: str,
    trigger: str | None,
    started_at: datetime | str | None,
    finished_at: datetime | str | None,
    error: str | None = None,
    outputs: Iterable[str] = (),
    owner: str | None = None,
    team: str | None = None,
) -> dict[str, Any] | None:
    """Publish `run.finished`. Returns the payload, or None for an ignored duplicate.

    `owner` and `team` name who the run target belongs to (a DAG's or job's owner and team), so consumers such as
    incidents can route a failure to them; engines that do not know them leave them None."""
    if state not in STATES:
        raise ValueError(f"run state must be one of {sorted(STATES)}, got {state!r}")
    key = (str(target_type), str(run_id))
    seen = _seen(ctx.bus)
    if key in seen:
        log.warning("run.finished already published for %s run %s; ignoring duplicate", *key)
        return None
    seen[key] = None
    while len(seen) > _SEEN_MAX:
        seen.popitem(last=False)
    payload = {
        "target_type": target_type,
        "target_id": target_id,
        "target_name": target_name,
        "run_id": run_id,
        "state": state,
        "trigger": trigger,
        "started_at": _iso(started_at),
        "finished_at": _iso(finished_at),
        "error": error,
        "outputs": [str(o) for o in (outputs or ())],
        "owner": owner,
        "team": team,
    }
    ctx.bus.publish(TOPIC, payload)
    return payload
