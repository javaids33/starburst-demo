from console_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="user_profile",
    title="User profiles",
    router=router,
    optional=["cost_model", "workload_classifier"],
)
