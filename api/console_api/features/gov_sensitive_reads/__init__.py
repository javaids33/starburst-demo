"""gov_sensitive_reads: who read sensitive columns, through which tool (view gov_sensitive_reads_v)."""

from __future__ import annotations

import logging
from pathlib import Path

from console_api.core.feature import Feature

from .ingest import backfill
from .router import router
from .worker import run

log = logging.getLogger("console.gov_sensitive_reads")


async def on_startup(ctx) -> None:  # noqa: ANN001
    @ctx.bus.on("tag.changed")
    async def _rescan(evt: dict) -> None:
        if evt.get("key") not in (None, "sensitivity") or not evt.get("fqn"):
            return
        table = ".".join(str(evt["fqn"]).split(".")[:3])
        await backfill(ctx, table, 30)


FEATURE = Feature(
    id="gov_sensitive_reads",
    title="Sensitive reads",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=on_startup,
    requires=["gov_tags"],
    optional=["lineage"],
)
