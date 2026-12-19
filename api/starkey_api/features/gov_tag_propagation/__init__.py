"""gov_tag_propagation: propagate sensitivity tags downstream along column lineage."""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="gov_tag_propagation",
    title="Tag propagation",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    requires=["lineage", "gov_tags"],
)
