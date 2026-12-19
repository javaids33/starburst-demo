"""calendar: calendar view data for schedules (occurrences, conflicts, detected schedules)."""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="calendar",
    title="Calendar",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    requires=["schedules"],
)
