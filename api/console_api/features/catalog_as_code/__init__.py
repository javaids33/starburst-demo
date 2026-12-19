"""catalog_as_code: git for the catalog. Exports the Iceberg catalog as a deterministic JSON tree and commits it.

The repository is a real git repo (pure-Python writer, no git binary required) in CONSOLE_CATALOG_GIT_DIR.
"""

from __future__ import annotations

from console_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="catalog_as_code",
    title="Catalog as code",
    router=router,
    optional=["bundle_export", "managed_mv", "schedules", "gov_metadata_import", "gov_tags"],
)
