"""lineage_ui: decorated lineage graph (freshness, owners, incidents, run state, health) for the dependency map."""

from __future__ import annotations

from starkey_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="lineage_ui",
    title="Lineage map",
    router=router,
    requires=["lineage"],
    optional=["freshness", "gov_tags", "incidents", "jobs", "health_score", "managed_mv_api"],
)
