import asyncio
import logging
import time
from typing import Any

from . import rules
from .service import IncidentsService

log = logging.getLogger("console.incidents")

EVENT_INTERVAL_S = 5.0
CLUSTER_INTERVAL_S = 60.0


async def run(ctx: Any) -> None:
    svc = IncidentsService(ctx)
    watch = rules.ClusterWatch(svc)
    next_cluster = 0.0
    while True:
        try:
            while await rules.process_events(ctx, svc) >= 500:
                pass
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("incidents: event processing failed")
        if time.monotonic() >= next_cluster:
            next_cluster = time.monotonic() + CLUSTER_INTERVAL_S
            try:
                await watch.check()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("incidents: cluster check failed")
        await asyncio.sleep(EVENT_INTERVAL_S)
