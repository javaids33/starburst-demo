from __future__ import annotations

from typing import Any

import pytest

from console_api.core.trino import TrinoError
from console_api.features.business_logic.service import BusinessLogicService
from console_api.features.sql_lint.service import SqlLintService
from console_api.testing.db import make_ctx
from console_api.testing.trino import FakeTrino

NATION_IO = (
    '{"inputTableColumnInfos":[{"table":{"catalog":"iceberg","schemaTable":{"schema":"demo","table":"t"}}}]}'
)


@pytest.fixture
def trino() -> FakeTrino:
    t = FakeTrino()
    t.when(r"EXPLAIN \(TYPE IO", rows=[[NATION_IO]])
    t.when(r"VALIDATE.*nope", error=TrinoError("Table 'iceberg.demo.nope' does not exist", "TABLE_NOT_FOUND",
                                               "USER_ERROR", line=1, column=60))
    return t


@pytest.fixture
def ctx(pg_db: Any, trino: FakeTrino) -> Any:
    c = make_ctx(db=pg_db, trino=trino, admins="admin")
    c.registry.register("service", "sql_lint", SqlLintService(c))
    c.registry.register("service", "business_logic", BusinessLogicService(c))
    return c
