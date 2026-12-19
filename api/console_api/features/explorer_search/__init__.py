"""explorer_search: global search across tables, views, columns and saved queries, ranked by popularity."""

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="explorer_search",
    title="Global search",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    optional=["usage", "query_editor", "catalog_explorer"],
)
