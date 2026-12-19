"""Recompute health scores every 5 minutes."""

from __future__ import annotations

import asyncio
import logging

from .service import HealthScoreService

log = logging.getLogger("console.health_score")
INTERVAL_S = 300.0


TOPICS = ("incident.opened", "incident.resolved", "run.finished")


def event_fqns(evt: dict) -> set[str]:
    out = {str(evt["fqn"]).lower()} if evt.get("fqn") else set()
    out.update(str(o).lower() for o in evt.get("outputs") or ())
    return out


async def _on_events(ctx, svc: HealthScoreService, topic: str) -> None:  # noqa: ANN001
    """Rescore just the affected tables when an incident opens/resolves or a run writes them."""
    async with ctx.bus.subscribe(topic) as sub:
        while True:
            evt = await sub.get(None)
            fqns = event_fqns(evt or {})
            if not fqns:
                continue
            try:
                await svc.compute_all(only=fqns)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("health_score targeted recompute failed")


async def run(ctx) -> None:  # noqa: ANN001
    svc = ctx.registry.service("health_score") or HealthScoreService(ctx)
    listeners = [asyncio.create_task(_on_events(ctx, svc, t)) for t in TOPICS]
    try:
        await _loop(svc)
    finally:
        for t in listeners:
            t.cancel()


async def _loop(svc: HealthScoreService) -> None:
    while True:
        try:
            await svc.compute_all()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("health_score computation failed")
        await asyncio.sleep(INTERVAL_S)
