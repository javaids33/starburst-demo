"""nl2sql_assistant: NL-to-SQL assistant API with a safety guard and a validate-repair loop."""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="nl2sql_assistant",
    title="NL2SQL assistant",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    requires=["llm_gateway", "nl2sql_context"],
)
