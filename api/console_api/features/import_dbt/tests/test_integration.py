# ruff: noqa: E501
"""Real Trino: the generated check SQL fails on failing rows and passes on none."""

from __future__ import annotations

from typing import Any

import pytest

from console_api.core.trino import TrinoClient, TrinoQueryError
from console_api.features.import_dbt.plan import build_plan

from .fixtures import build

pytestmark = pytest.mark.integration


@pytest.fixture
async def trino_real() -> Any:
    t = TrinoClient("http://localhost:8080")
    try:
        await t.execute_checked("SELECT 1")
    except Exception as e:
        pytest.skip(f"trino unavailable: {e}")
    yield t
    await t.aclose()


async def test_failing_test_fails_and_passing_test_passes(trino_real: Any) -> None:
    m = build()
    nn = m["nodes"]["test.jaffle.not_null_customers_customer_id"]
    nn["compiled_code"] = "select 1 as customer_id where false"
    rel = m["nodes"]["test.jaffle.relationships_orders_customer_id"]
    rel["compiled_code"] = "select * from (values (1), (2)) as t(customer_id)"
    warn = m["nodes"]["test.jaffle.unique_orders_order_id"]
    warn["compiled_code"] = "select * from (values (1), (2)) as t(order_id)"
    jobs = {j["name"]: j for j in build_plan(m).jobs}
    ok = await trino_real.execute_checked(jobs["dbt.jaffle.test.not_null_customers_customer_id"]["statements"][0]["sql"])
    assert ok.rows[0][0] == 0
    with pytest.raises(TrinoQueryError, match="relationships_orders_customer_id failed"):
        await trino_real.execute_checked(jobs["dbt.jaffle.test.relationships_orders_customer_id"]["statements"][0]["sql"])
    w = await trino_real.execute_checked(jobs["dbt.jaffle.test.unique_orders_order_id"]["statements"][0]["sql"])
    assert w.rows[0][0] == 2
