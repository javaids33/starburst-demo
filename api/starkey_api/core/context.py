"""Ctx: the handle every handler, worker and on_startup receives.

from starkey_api.core.deps import get_ctx
@router.get("")
async def list_things(ctx: Ctx = Depends(get_ctx)): rows = await ctx.db.fetch(...)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from .bus import EventBus
from .registry import Registry
from .settings import Settings, get_settings

log = logging.getLogger("starkey.context")


@dataclass
class Ctx:
    db: Any  # core.db.Db (or testing FakeDb)
    trino: Any  # core.trino.TrinoClient from api_trino's get_trino(); None when that module is unavailable
    settings: Settings
    bus: EventBus
    registry: Registry
    log: logging.Logger = field(default_factory=lambda: logging.getLogger("starkey"))

    def for_feature(self, feature_id: str) -> Ctx:
        """Same shared resources with a feature-scoped logger (starkey.<feature_id>)."""
        flog = logging.getLogger(f"starkey.{feature_id}")
        return Ctx(self.db, self.trino, self.settings, self.bus, self.registry, flog)


def load_trino(settings: Settings | None = None) -> Any:
    """api_trino's cached client, imported lazily so api_core works before api_trino is merged."""
    try:
        from . import trino as trino_mod  # type: ignore[attr-defined]
    except ImportError as e:
        log.warning("starkey_api.core.trino unavailable (%s); ctx.trino is None", e)
        return None
    try:
        return trino_mod.get_trino()
    except Exception:
        log.exception("get_trino() failed; ctx.trino is None")
        return None


def create_ctx(
    *,
    db: Any,
    settings: Settings | None = None,
    trino: Any = None,
    bus: EventBus | None = None,
    registry: Registry | None = None,
) -> Ctx:
    settings = settings or get_settings()
    return Ctx(
        db=db,
        trino=trino if trino is not None else load_trino(settings),
        settings=settings,
        bus=bus or EventBus(),
        registry=registry or Registry(),
        log=logging.getLogger("starkey"),
    )
