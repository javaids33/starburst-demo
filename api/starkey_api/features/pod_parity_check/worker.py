"""Optional nightly worker: set POD_PARITY_NIGHTLY=1 to check every pod table once per POD_PARITY_INTERVAL_S (24h)."""

from __future__ import annotations

import asyncio
import os
from typing import Any

from .service import PodParityService

FIRST_RUN_DELAY_S = 60.0
DEFAULT_INTERVAL_S = 86400.0


def enabled() -> bool:
    return os.environ.get("POD_PARITY_NIGHTLY", "").lower() in ("1", "true", "yes")


async def run(ctx: Any) -> None:
    if not enabled():
        return
    interval = float(os.environ.get("POD_PARITY_INTERVAL_S", DEFAULT_INTERVAL_S))
    await asyncio.sleep(FIRST_RUN_DELAY_S)
    while True:
        try:
            res = await PodParityService(ctx).run_all()
            ctx.log.info("pod_parity_check nightly: %s", res)
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("pod_parity_check nightly run failed")
        await asyncio.sleep(interval)
