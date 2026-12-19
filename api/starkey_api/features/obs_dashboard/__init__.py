"""obs_dashboard: built-in observability overview (reads query_events only; no tables)."""

from starkey_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="obs_dashboard",
    title="Observability overview",
    router=router,
)
