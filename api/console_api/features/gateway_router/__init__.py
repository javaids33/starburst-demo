"""gateway_router: optional trino-gateway workload router (profile gateway)."""

from pathlib import Path

from console_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="gateway_router",
    title="Gateway router",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    requires=["workload_classifier"],
)
