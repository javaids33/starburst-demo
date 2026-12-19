"""catalog_rollout: live connector config rollout via a canary catalog, watched, with automatic rollback.

Uses services catalogs_admin, connector_health and incidents (resolved lazily from the registry).
"""

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="catalog_rollout",
    title="Catalog rollout",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    requires=["catalogs_admin", "connector_health", "incidents"],
)
