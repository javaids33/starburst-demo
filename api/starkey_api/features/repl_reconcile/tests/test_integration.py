"""Integration on the shared stack: scratch source + target tables in iceberg.scratch_repl_reconcile."""

from __future__ import annotations

import os
from typing import Any

import pytest

from starkey_api.core.trino import TrinoClient
from starkey_api.features.repl_reconcile import engine
from starkey_api.testing.db import make_ctx

pytestmark = [pytest.mark.integration, pytest.mark.pg_features("repl_jobs", "repl_reconcile")]

S = "iceberg.scratch_repl_reconcile"
JOB = {"id": 1, "name": "it", "source_catalog": "iceberg", "src_schema": "scratch_repl_reconcile",
       "src_table": "src", "target_catalog": "iceberg", "target_schema": "scratch_repl_reconcile",
       "target_table": "tgt", "pk_columns": ["a", "b"], "cursor_column": None}


class Jobs:
    async def get(self, job_id: Any) -> dict[str, Any]:
        return JOB


async def _q(t: TrinoClient, sql: str) -> list[list[Any]]:
    res = await t.execute(sql, user="starkey", source="starkey-internal")
    assert res.error is None, f"{sql}: {res.error}"
    return res.rows


@pytest.fixture
async def real(pg_db: Any) -> Any:
    t = TrinoClient(os.environ.get("STARKEY_TEST_TRINO_URL", "http://localhost:8080"))
    await _q(t, f"CREATE SCHEMA IF NOT EXISTS {S}")
    for n in ("src", "tgt"):
        await _q(t, f"DROP TABLE IF EXISTS {S}.{n}")
    await _q(t, f"CREATE TABLE {S}.src AS SELECT CAST(CASE WHEN x % 7 = 0 THEN NULL ELSE x END AS bigint) a, "
                f"CAST(CASE WHEN x % 5 = 0 AND x % 7 <> 0 THEN NULL ELSE 'k' || CAST(x AS varchar) END AS varchar) b, "
                f"x v "
                f"FROM UNNEST(sequence(1, 300)) AS u(x)")
    await _q(t, f"CREATE TABLE {S}.tgt AS SELECT * FROM {S}.src")
    ctx = make_ctx(db=pg_db, trino=t)
    ctx.registry.register("service", "repl_jobs", Jobs())
    try:
        yield ctx, t
    finally:
        for n in ("src", "tgt"):
            await t.execute(f"DROP TABLE IF EXISTS {S}.{n}", user="starkey", source="starkey-internal")
        await t.execute(f"DROP SCHEMA IF EXISTS {S}", user="starkey", source="starkey-internal")
        await t.aclose()


async def test_hard_deletes_found_and_applied(real: Any) -> None:
    ctx, t = real
    clean = await engine.reconcile(ctx, JOB, "keys")
    assert clean["error"] is None and clean["extra_in_target"] == 0 and clean["missing_in_target"] == 0
    assert clean["source_count"] == clean["target_count"] == 300
    await _q(t, f"DELETE FROM {S}.src WHERE v IN (3, 7, 10, 35, 100)")  # includes NULL-component keys
    r = await engine.reconcile(ctx, JOB, "keys")
    assert r["extra_in_target"] == 5 and r["missing_in_target"] == 0 and r["applied"] is False
    assert (await engine.reconcile(ctx, JOB, "counts"))["extra_in_target"] == 5
    r = await engine.reconcile(ctx, JOB, "keys", apply_deletes=True)
    assert r["applied"] is True and r["extra_in_target"] == 5
    assert (await _q(t, f"SELECT count(*) FROM {S}.tgt"))[0][0] == 295
    again = await engine.reconcile(ctx, JOB, "keys")
    assert again["extra_in_target"] == 0 and again["missing_in_target"] == 0
