"""profile_to_check: one-click scheduled check from a personal query profile (My queries -> check + schedule)."""

from console_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="profile_to_check",
    title="Schedule check from query",
    router=router,
    requires=["quality_checks", "schedules"],
    optional=["user_profile", "incidents", "subscriptions", "notify"],
)
