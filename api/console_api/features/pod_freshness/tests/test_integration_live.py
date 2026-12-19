"""Live check against the shared Trino on a scratch Iceberg table (created and dropped here).

Mirrors the iceberg.demo.t scenario without touching shared schemas: head served -> fresh; an insert the pod has
not loaded -> lag 1, then lagging once the clock passes lagging_s; an unknown snapshot -> unknown.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import pytest

from console_api.core.trino import TrinoClient
from console_api.features.pod_freshness.service import sample_all
from console_api.testing.db import FakeDb, make_ctx

pytestmark = pytest.mark.integration

TRINO_URL = os.environ.get("CONSOLE_TEST_TRINO_URL", "http://localhost:8080")
SCHEMA = "scratch_pod_freshness"


class FakeRegistry:
    def __init__(self):
        self.tables = []

    async def list_tables(self):
        return self.tables


@pytest.fixture
async def trino():
    client = TrinoClient(TRINO_URL)
    try:
        await client.execute(f"DROP TABLE IF EXISTS iceberg.{SCHEMA}.t")
        await client.execute(f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}")
        await client.execute_checked(f"CREATE SCHEMA iceberg.{SCHEMA}")
        await client.execute_checked(f"CREATE TABLE iceberg.{SCHEMA}.t (id bigint)")
        yield client
    finally:
        await client.execute(f"DROP TABLE IF EXISTS iceberg.{SCHEMA}.t")
        await client.execute(f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}")
        await client.aclose()


async def _head(trino):
    r = await trino.execute_checked(
        f'SELECT snapshot_id FROM iceberg.{SCHEMA}."t$snapshots" ORDER BY committed_at DESC LIMIT 1'
    )
    return int(r.rows[0][0])


async def test_fresh_then_lagging_then_unknown(trino):
    await trino.execute_checked(f"INSERT INTO iceberg.{SCHEMA}.t VALUES (1)")
    served = await _head(trino)
    reg = FakeRegistry()
    pod = {"pod_id": "p1", "schema": SCHEMA, "table": "t", "served_snapshot_id": served}
    reg.tables = [pod]
    db = FakeDb().when(r"FROM pod_freshness_settings", [{"lagging_s": 60, "stale_s": 600}])
    ctx = make_ctx(db=db, trino=trino)
    ctx.registry.register("service", "pod_registry", reg)

    def last():
        return db.calls(r"INSERT INTO pod_freshness_samples")[-1][1]

    now = datetime.now(UTC)
    await sample_all(ctx, now)
    assert (last()[5], last()[7]) == (0, "fresh")

    await trino.execute_checked(f"INSERT INTO iceberg.{SCHEMA}.t VALUES (2)")
    await sample_all(ctx, datetime.now(UTC))
    assert (last()[5], last()[7]) == (1, "fresh")
    await sample_all(ctx, datetime.now(UTC) + timedelta(seconds=120))
    assert (last()[5], last()[7]) == (1, "lagging")
    await sample_all(ctx, datetime.now(UTC) + timedelta(seconds=900))
    assert last()[7] == "stale"

    pod["served_snapshot_id"] = 123
    await sample_all(ctx, datetime.now(UTC))
    assert last()[7] == "unknown"
