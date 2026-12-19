"""nl2sql_eval: NL-to-SQL evaluation harness on the tpch catalog (admin only).

/api/v1/nl2sql_eval: GET /cases, POST /runs (background), GET /runs, GET /runs/{id}.
"""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="nl2sql_eval",
    title="NL2SQL evaluation",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    requires=["nl2sql_assistant"],
    optional=["llm_gateway", "nl2sql_context"],
)
