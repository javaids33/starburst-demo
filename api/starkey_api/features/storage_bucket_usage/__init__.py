"""Storage bucket usage: object-store usage per bucket/prefix over time and orphan-file estimates per Iceberg table."""

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="storage_bucket_usage",
    title="Storage bucket usage",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    requires=["storage_growth"],
)
