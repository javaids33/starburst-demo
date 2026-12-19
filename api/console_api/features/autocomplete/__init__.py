from console_api.core.feature import Feature

from .router import router

# usage is a soft dependency: ranking falls back to alphabetical when usage data (or the feature) is absent.
FEATURE = Feature(
    id="autocomplete",
    title="SQL autocomplete",
    router=router,
    optional=["usage"],
)
