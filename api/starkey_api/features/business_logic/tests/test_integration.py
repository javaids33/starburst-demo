"""Real Trino + Postgres: deployed view queryable, routine in memory, redeploy after 'restart'."""

from __future__ import annotations

from typing import Any

import pytest

from starkey_api.core.trino import TrinoClient
from starkey_api.features.business_logic import service, worker
from starkey_api.features.sql_lint.service import SqlLintService
from starkey_api.testing.db import make_ctx

pytestmark = [pytest.mark.integration, pytest.mark.pg_features("business_logic")]

SCHEMA = "scratch_business_logic"


@pytest.fixture
async def ctx(pg_db: Any) -> Any:
    t = TrinoClient("http://localhost:8080")
    try:
        await t.execute_checked("SELECT 1")
    except Exception as e:
        pytest.skip(f"trino unavailable: {e}")
    await t.execute_checked(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    await t.execute_checked(f"CREATE SCHEMA IF NOT EXISTS memory.{SCHEMA}")
    await t.execute_checked(f"CREATE TABLE IF NOT EXISTS iceberg.{SCHEMA}.t AS SELECT 1 AS a, 2 AS b")
    c = make_ctx(db=pg_db, trino=t, admins="admin")
    c.registry.register("service", "sql_lint", SqlLintService(c))
    yield c
    await t.execute(f"DROP VIEW IF EXISTS iceberg.{SCHEMA}.v_t")
    await t.execute(f"DROP TABLE IF EXISTS iceberg.{SCHEMA}.t")
    await t.execute(f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}")
    await t.execute(f"DROP FUNCTION IF EXISTS memory.{SCHEMA}.add_one(integer)")
    await t.execute(f"DROP SCHEMA IF EXISTS memory.{SCHEMA}")


async def test_view_and_routine_live(ctx: Any) -> None:
    v = await service.create_asset(ctx, {"kind": "view", "fqname": f"iceberg.{SCHEMA}.v_t", "description": "d",
                                         "sql": f"SELECT a, b FROM iceberg.{SCHEMA}.t"}, "it")
    deps = await service.dependencies(ctx, v)
    assert deps["reads"] == [f"iceberg.{SCHEMA}.t"]
    bad = await service.create_asset(ctx, {"kind": "view", "fqname": f"iceberg.{SCHEMA}.v_bad",
                                           "sql": f"SELECT * FROM iceberg.{SCHEMA}.nope"}, "it")
    with pytest.raises(service.ValidationFailed):
        await service.deploy_asset(ctx, bad)
    res = await ctx.trino.execute(f"SHOW TABLES FROM iceberg.{SCHEMA} LIKE 'v_bad'")
    assert res.rows == []

    await service.deploy_asset(ctx, v)
    res = await ctx.trino.execute_checked(f"SELECT a + b FROM iceberg.{SCHEMA}.v_t")
    assert res.rows == [[3]]

    r = await service.create_asset(ctx, {
        "kind": "routine", "fqname": f"memory.{SCHEMA}.add_one",
        "sql": f"CREATE FUNCTION memory.{SCHEMA}.add_one(x integer) RETURNS integer RETURN x + 1"}, "it")
    await service.deploy_asset(ctx, r)
    res = await ctx.trino.execute_checked(f"SELECT memory.{SCHEMA}.add_one(4)")
    assert res.rows == [[5]]

    await ctx.trino.execute_checked(f"DROP FUNCTION memory.{SCHEMA}.add_one(integer)")  # simulated restart
    assert (await worker.redeploy_routines(ctx)) == {f"memory.{SCHEMA}.add_one": "ok"}
    res = await ctx.trino.execute_checked(f"SELECT memory.{SCHEMA}.add_one(9)")
    assert res.rows == [[10]]
