"""query_history: query history list, failure explorer and summary API (reads core query_events)."""

from console_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="query_history",
    title="Query history",
    router=router,
    migrations_dir=None,  # read-only over core query_events; owns no tables
)
