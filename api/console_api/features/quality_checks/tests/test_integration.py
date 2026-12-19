"""Integration: real Trino 484 + Postgres. Uses iceberg.scratch_quality_checks (created and dropped here)."""

from __future__ import annotations

import os
from typing import Any

import pytest

from console_api.core.trino import TrinoClient
from console_api.features.quality_checks import engine, service
from console_api.testing.db import make_ctx

from .conftest import FakeIncidents

pytestmark = [pytest.mark.integration, pytest.mark.pg_features("quality_checks")]

SCHEMA = "iceberg.scratch_quality_checks"
FQN = f"{SCHEMA}.t"


@pytest.fixture
async def real(pg_db: Any) -> Any:
    trino = TrinoClient(os.environ.get("CONSOLE_TEST_TRINO_URL", "http://localhost:8080"))
    for sql in (f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}", f"DROP TABLE IF EXISTS {FQN}",
                f"CREATE TABLE {FQN} AS SELECT * FROM (VALUES (1, 'a'), (2, 'b'), (2, CAST(NULL AS varchar))) "
                "AS v(id, s)"):
        res = await trino.execute(sql, user="console", source="console-internal")
        assert res.error is None, res.error
    ctx = make_ctx(db=pg_db, trino=trino)
    ctx.registry.register("service", "incidents", FakeIncidents())
    try:
        yield ctx
    finally:
        await trino.execute(f"DROP TABLE IF EXISTS {FQN}", user="console", source="console-internal")
        await trino.execute(f"DROP SCHEMA IF EXISTS {SCHEMA}", user="console", source="console-internal")
        await trino.aclose()


async def _run(ctx: Any, name: str, kind: str, params: dict[str, Any], sql: str | None = None) -> dict[str, Any]:
    chk = await service.create(ctx, {"fqn": FQN, "name": name, "kind": kind, "params": params, "sql": sql})
    return await engine.run_check(ctx, chk)


async def test_templates_against_trino(real: Any) -> None:
    assert (await _run(real, "a", "row_count_min", {"min": 1}))["status"] == "pass"
    r = await _run(real, "b", "row_count_min", {"min": 1_000_000})
    assert r["status"] == "fail" and float(r["observed_value"]) == 3
    assert [i["dedup_key"] for i in real.registry.service("incidents").opened] == [f"check:{r['check_id']}"]
    assert (await _run(real, "c", "unique", {"column": "id"}))["status"] == "fail"  # id 2 twice
    assert (await _run(real, "d", "null_pct_max", {"column": "s", "max_pct": 50}))["status"] == "pass"
    assert (await _run(real, "e", "null_pct_max", {"column": "s", "max_pct": 10}))["status"] == "fail"
    assert (await _run(real, "f", "range", {"column": "id", "min": 1, "max": 2}))["status"] == "pass"
    assert (await _run(real, "g", "custom_sql", {}, f"SELECT id FROM {FQN} WHERE id > 99"))["status"] == "pass"
    assert (await _run(real, "h", "custom_sql", {}, f"SELECT count(*) = 3 FROM {FQN}"))["status"] == "pass"
    r = await _run(real, "i", "custom_sql", {}, f"SELECT nope FROM {FQN}")
    assert r["status"] == "error" and "nope" in r["message"]
    assert (await _run(real, "j", "unique", {"column": "id", "sample_pct": 100}))["status"] == "fail"
