"""Reconcile worker: every 60s re-create missing managed catalogs whose desired_state is active."""

from __future__ import annotations

import asyncio
import logging

from .service import CatalogsAdminService

log = logging.getLogger("starkey.catalogs_admin")
INTERVAL_S = 60.0


async def run(ctx) -> None:
    svc = CatalogsAdminService(ctx)
    while True:
        try:
            await svc.reconcile()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("catalog reconcile failed: %s", e)
        await asyncio.sleep(INTERVAL_S)
