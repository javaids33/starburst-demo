"""query_editor: saved/shared SQL queries and personal editor history (backend for the Query editor UI)."""

from pathlib import Path

from console_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="query_editor",
    title="Query editor",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
)
