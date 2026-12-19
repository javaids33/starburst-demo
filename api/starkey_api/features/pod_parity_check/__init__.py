"""pod_parity_check: validates that a pod serves the same aggregates as Trino at the pod's pinned snapshot."""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="pod_parity_check",
    title="Pod parity check",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    requires=["pod_registry", "pod_freshness"],
)
