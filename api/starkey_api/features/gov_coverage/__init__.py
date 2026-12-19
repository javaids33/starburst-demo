"""gov_coverage: metadata coverage scorecard (owner, team, oncall, support channel, description, sensitivity)."""

from __future__ import annotations

from starkey_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="gov_coverage",
    title="Metadata coverage",
    router=router,
    requires=["gov_inventory", "gov_tags"],
)
