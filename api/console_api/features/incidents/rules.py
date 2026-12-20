"""Built-in rules: failed writes (query events), failed runs (bus), cluster down (probe)."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from console_api.core import watermark

from .service import IncidentsService

log = logging.getLogger("console.incidents")

DEFAULT_ADHOC_SOURCES = ("trino-cli", "console-editor", "jupyter")
DEFAULT_RUN_TARGETS = ("job", "dag", "repl", "cdc")
SKIP_RUN_TARGETS = ("check", "mv")  # owned by quality_checks / managed_mv


def write_key(fqn: str) -> str:
    return f"write:{fqn}"


def run_key(target_type: str, target_id: Any, fqn: str | None) -> str:
    return f"{target_type}:{target_id}:{fqn or ''}"


async def is_adhoc(ctx: Any, ev: dict[str, Any], params: dict[str, Any]) -> bool:
    """True when the event came from an interactive/ad hoc client."""
    try:
        r = await ctx.db.fetchrow(
            "SELECT workload_type FROM workload_classifier_v WHERE query_id = %s", ev.get("query_id")
        )
        if r is not None:
            return str(r.get("workload_type") or "").lower() == "adhoc"
    except Exception:
        pass  # view not installed: fall back to the source list
    sources = params.get("adhoc_sources") or DEFAULT_ADHOC_SOURCES
    return (ev.get("source") or "") in sources


async def handle_query_event(svc: IncidentsService, ev: dict[str, Any]) -> str | None:
    """Process one completed query event. Returns 'opened'/'resolved'/None (idempotent for replays)."""
    out = ev.get("output_table")
    if not out:
        return None
    state = ev.get("state")
    if state == "FINISHED":
        res = await svc.resolve(dedup_key=write_key(out), resolution="a later write succeeded")
        return "resolved" if res else None
    if state != "FAILED":
        return None
    rule = await svc.rule("write_failed")
    if not rule["enabled"]:
        return None
    params = rule["params"]
    if (
        ev.get("error_type") == "USER_ERROR"
        and params.get("ignore_adhoc_user_errors", True)
        and await is_adhoc(svc.ctx, ev, params)
    ):
        return None
    msg = (ev.get("failure_message") or ev.get("error_code") or "write failed")[:500]
    await svc.open(
        "write_failed",
        f"Write to {out} failed",
        "warning",
        fqn=out,
        detail={
            "query_id": ev.get("query_id"), "user": ev.get("user_name"), "source": ev.get("source"),
            "error_code": ev.get("error_code"), "error_type": ev.get("error_type"), "error": msg,
        },
        dedup_key=write_key(out),
        source_feature="incidents",
    )
    return "opened"


async def process_events(ctx: Any, svc: IncidentsService, limit: int = 500) -> int:
    n = 0
    async with watermark.batch(ctx, "incidents", limit=limit) as rows:
        for ev in rows:
            await handle_query_event(svc, ev)
            n += 1
    return n


async def handle_run_finished(svc: IncidentsService, evt: dict[str, Any]) -> None:
    tt, tid = evt.get("target_type"), evt.get("target_id")
    if tt in SKIP_RUN_TARGETS or tt not in DEFAULT_RUN_TARGETS:
        return
    rule = await svc.rule("run_failed")
    if not rule["enabled"]:
        return
    state = evt.get("state")
    if state == "succeeded":
        await svc.resolve(dedup_key=f"{tt}:{tid}:", resolution="a later run succeeded", prefix=True)
    elif state == "failed":
        outputs = [o for o in (evt.get("outputs") or []) if o] or [None]
        name = evt.get("target_name") or f"{tt} {tid}"
        for fqn in outputs:
            await svc.open(
                "run_failed",
                f"{tt} {name} failed" + (f" writing {fqn}" if fqn else ""),
                "warning",
                fqn=fqn,
                detail={
                    "run_id": evt.get("run_id"), "error": evt.get("error"),
                    "outputs": list(evt.get("outputs") or []), "target_type": tt, "target_id": tid,
                    "trigger": evt.get("trigger"),
                    # route to the DAG's or job's team (the list's Team column reads detail.team, then the owner)
                    **{k: evt[k] for k in ("owner", "team") if evt.get(k)},
                },
                dedup_key=run_key(tt, tid, fqn),
                source_feature="incidents",
            )


class ClusterWatch:
    """cluster_down: latest sample up=false, or /v1/info unreachable twice in a row."""

    KEY = "cluster_down"

    def __init__(self, svc: IncidentsService) -> None:
        self.svc = svc
        self.misses = 0

    async def _probe(self) -> bool:
        ctx = self.svc.ctx
        if ctx.trino is None:
            return True
        try:
            await asyncio.wait_for(ctx.trino.rest_get("/v1/info"), 5.0)
            return True
        except Exception:
            return False

    async def check(self) -> str | None:
        ctx = self.svc.ctx
        if not (await self.svc.rule("cluster_down"))["enabled"]:
            return None
        down = False
        reason = ""
        overview = ctx.registry.get("service", "cluster_overview")
        if overview is not None:
            try:
                s = overview.latest_sample()
                if asyncio.iscoroutine(s):
                    s = await s
                if s is not None and s.get("up") is False:
                    down, reason = True, "latest cluster sample reported up=false"
            except Exception:
                log.debug("cluster_overview.latest_sample failed", exc_info=True)
        if not down:
            if await self._probe():
                self.misses = 0
            else:
                self.misses += 1
                if self.misses >= 2:
                    down, reason = True, "/v1/info unreachable twice"
        if down:
            await self.svc.open(
                "cluster_down", "Trino cluster is down", "critical",
                detail={"reason": reason}, dedup_key=self.KEY, source_feature="incidents",
            )
            return "down"
        res = await self.svc.resolve(dedup_key=self.KEY, resolution="cluster is reachable again")
        return "resolved" if res else None
