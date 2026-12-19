"""gov_audience_flagging: flag sensitive data read by broader-audience dashboards/apps."""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="gov_audience_flagging",
    title="Audience exposure",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    requires=["gov_sensitive_reads"],
    optional=["impact_analysis", "incidents", "teams"],
)
