"""gov_owner_inference: rule-based owner/producer inference from completed write events."""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="gov_owner_inference",
    title="Owner inference",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    requires=["gov_tags"],
    optional=["teams"],
)
