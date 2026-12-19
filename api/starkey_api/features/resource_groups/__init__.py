"""resource_groups: DB-backed Trino resource groups manager (groups tree, selectors, live status)."""

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="resource_groups",
    title="Resource groups",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
)
