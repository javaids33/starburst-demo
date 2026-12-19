"""Settings: per-user preferences, Trino session properties browser and About page. Mounted at /api/v1/settings."""

from pathlib import Path

from console_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="settings",
    title="Settings",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
)
