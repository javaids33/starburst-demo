"""pod_policy_compiler: row-filter / column-mask policies compiled to Trino load queries for embedded data pods."""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="pod_policy_compiler",
    title="Pod policies",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    requires=["gov_tags"],
    optional=["pod_registry"],
)
