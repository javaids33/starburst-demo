"""Live check on a scratch Iceberg table: the pod is pinned to the FIRST snapshot while the head has moved on."""

from __future__ import annotations

import json
import os

import httpx
import pytest

from console_api.core.trino import TrinoClient
from console_api.features.pod_parity_check.service import PodParityService
from console_api.testing.db import FakeDb, make_ctx

pytestmark = pytest.mark.integration

TRINO_URL = os.environ.get("CONSOLE_TEST_TRINO_URL", "http://localhost:8080")
SCHEMA = "scratch_pod_parity_check"
POD = "7b1e3c52-9d1a-4f3e-8a57-2c6f0e9d1a11"


class FakeRegistry:
    def __init__(self, tables):
        self.tables = tables

    async def list_tables(self):
        return self.tables


@pytest.fixture
async def trino():
    client = TrinoClient(TRINO_URL)
    try:
        await client.execute(f"DROP TABLE IF EXISTS iceberg.{SCHEMA}.t")
        await client.execute(f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}")
        await client.execute_checked(f"CREATE SCHEMA iceberg.{SCHEMA}")
        await client.execute_checked(f"CREATE TABLE iceberg.{SCHEMA}.t (id bigint, amt decimal(10,2), tag varchar)")
        yield client
    finally:
        await client.execute(f"DROP TABLE IF EXISTS iceberg.{SCHEMA}.t")
        await client.execute(f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}")
        await client.aclose()


def pod(agg):
    def handler(req: httpx.Request) -> httpx.Response:
        sql = json.loads(req.content)["sql"]
        if "LIMIT 0" in sql:
            return httpx.Response(200, json={"columns": ["id", "amt", "tag"], "rows": []})
        return httpx.Response(200, json={"columns": [], "rows": [agg]})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_pinned_snapshot_parity(trino):
    await trino.execute_checked(f"INSERT INTO iceberg.{SCHEMA}.t VALUES (1, 1.50, 'a'), (2, 2.50, 'b')")
    snap = int((await trino.execute_checked(
        f'SELECT snapshot_id FROM iceberg.{SCHEMA}."t$snapshots" ORDER BY committed_at DESC LIMIT 1')).rows[0][0])
    await trino.execute_checked(f"INSERT INTO iceberg.{SCHEMA}.t VALUES (3, 10.00, 'c')")  # head moves on
    tbl = {"pod_id": POD, "endpoint": "http://pod", "schema": SCHEMA, "table": "t", "alias": None,
           "served_snapshot_id": snap}
    db = FakeDb().when(r"FROM pod_registry_tables", [{"row_filter": None}]).when(
        r"INSERT INTO pod_parity_check_runs", [{"id": 1}])
    ctx = make_ctx(db=db, trino=trino)
    ctx.registry.register("service", "pod_registry", FakeRegistry([tbl]))

    good = await PodParityService(ctx, http=pod([2, 3, 1, 2, "4.00", "1.50", "2.50"])).run(POD, "t")
    assert good["ok"] is True, good

    head_like = await PodParityService(ctx, http=pod([3, 6, 1, 3, "14.00", "1.50", "10.00"])).run(POD, f"{SCHEMA}.t")
    assert head_like["ok"] is False
    assert {d["metric"] for d in head_like["diffs"]} == {"count", "sum", "max"}

    db.when(r"FROM pod_registry_tables", [{"row_filter": "id > 1"}])
    filtered = await PodParityService(ctx, http=pod([1, 2, 2, 2, "2.50", "2.50", "2.50"])).run(POD, "t")
    assert filtered["ok"] is True, filtered
