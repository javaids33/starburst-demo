"""Feature descriptor. Every `starkey_api/features/<id>/__init__.py` defines `FEATURE = Feature(...)`.

    from pathlib import Path
    from starkey_api.core.feature import Feature
    from .router import router
    from .worker import run

    FEATURE = Feature(
        id="dag", title="SQL DAGs", router=router,
        migrations_dir=Path(__file__).parent / "migrations",
        workers=[run], on_startup=startup, requires=["jobs"], optional=["schedules"],
    )

workers / on_startup are `async fn(ctx)`. on_startup may only `ctx.registry.register(...)` and subscribe to
`ctx.bus`; resolve other features' services lazily at call time and handle None.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fastapi import APIRouter

    from .context import Ctx

FEATURE_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")

CtxFn = Callable[["Ctx"], Awaitable[Any]]


@dataclass
class Feature:
    id: str
    title: str
    router: APIRouter | None = None
    migrations_dir: str | Path | None = None
    workers: list[CtxFn] = field(default_factory=list)
    on_startup: CtxFn | None = None
    requires: list[str] = field(default_factory=list)  # hard deps: missing/failed/disabled -> this feature fails
    optional: list[str] = field(default_factory=list)  # soft ordering hints only

    def __post_init__(self) -> None:
        if not FEATURE_ID_RE.match(self.id or ""):
            raise ValueError(f"invalid feature id {self.id!r}: must match ^[a-z][a-z0-9_]*$")
        self.workers = list(self.workers or [])
        self.requires = list(self.requires or [])
        self.optional = list(self.optional or [])
