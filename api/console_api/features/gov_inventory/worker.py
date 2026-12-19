"""Worker: crawl all catalogs once on startup, then every 5 minutes."""

from __future__ import annotations

import asyncio
import logging

from .service import crawl

log = logging.getLogger("console.gov_inventory")

INTERVAL_S = 300.0


async def run(ctx) -> None:  # noqa: ANN001
    while True:
        try:
            summary = await crawl(ctx)
            log.info("gov_inventory crawl %s: %s", summary.status,
                     ", ".join(f"{c.catalog}={c.status}" for c in summary.catalogs))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("gov_inventory crawl failed")
        await asyncio.sleep(INTERVAL_S)
