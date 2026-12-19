"""Worker: full reindex on startup, then every 10 minutes."""

from __future__ import annotations

import asyncio
import logging

from . import service

log = logging.getLogger("console.explorer_search")

REINDEX_INTERVAL_S = 600.0


async def run(ctx) -> None:  # noqa: ANN001
    while True:
        try:
            await service.reindex(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("explorer_search reindex failed")
        await asyncio.sleep(REINDEX_INTERVAL_S)
