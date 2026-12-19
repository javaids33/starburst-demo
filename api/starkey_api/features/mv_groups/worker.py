"""Every 60s regenerate group DAGs whose MV definitions changed."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from . import service

log = logging.getLogger("starkey.mv_groups")
INTERVAL_S = 60.0


async def run(ctx: Any) -> None:
    while True:
        try:
            await service.sync_all(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("mv_groups sync failed")
        await asyncio.sleep(INTERVAL_S)
