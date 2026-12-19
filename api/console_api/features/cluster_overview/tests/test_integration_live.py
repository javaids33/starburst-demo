"""Live checks against the shared Trino (and Postgres for the sample store). Needs the stack; run with -m integration.

A long TPC-H scan is started through core.trino, found in the live list, killed through the admin endpoint and
confirmed gone. Scratch Postgres schema is created and dropped by temp_db.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from console_api.core.trino import TrinoClient
from console_api.features.cluster_overview.service import collect_sample
from console_api.features.cluster_overview.worker import sample_once
from console_api.testing.db import app_client, temp_db

TRINO_URL = os.environ.get("CONSOLE_TEST_TRINO_URL", "http://localhost:8080")
DB_URL = os.environ.get("CONSOLE_TEST_DATABASE_URL")

pytestmark = pytest.mark.integration


@pytest.fixture
async def live_trino():
    client = TrinoClient(TRINO_URL)
    yield client
    await client.aclose()


async def test_live_sample_is_up(live_trino):
    sample = await collect_sample(live_trino)
    assert sample["up"] is True
    assert sample["active_nodes"] >= 1
    assert sample["heap_max_bytes"] and sample["heap_max_bytes"] > 0


@pytest.mark.skipif(not DB_URL, reason="CONSOLE_TEST_DATABASE_URL not set")
async def test_samples_are_stored(live_trino):
    async with temp_db(["cluster_overview"], url=DB_URL) as db:
        for _ in range(3):
            await sample_once(_Ctx(db, live_trino))
        rows = await db.fetch("SELECT count(*) AS n FROM cluster_overview_samples WHERE up")
        assert rows[0]["n"] == 3


class _Ctx:
    def __init__(self, db, trino):
        self.db = db
        self.trino = trino
        import logging

        self.log = logging.getLogger("console.test")


@pytest.mark.skipif(not DB_URL, reason="CONSOLE_TEST_DATABASE_URL not set")
async def test_summary_and_live_kill_roundtrip(live_trino):
    qid = None
    try:
        async with temp_db(["cluster_overview"], url=DB_URL) as db:
            # Start a long scan as a normal user so it shows in the live list.
            started = await live_trino.start(
                "SELECT count(*) FROM tpch.sf100.lineitem a JOIN tpch.sf100.lineitem b ON a.orderkey = b.partkey",
                user="admin",
                source="console-cluster_overview_test",
                max_rows=10,
            )
            qid = started.query_id
            assert qid
            async with app_client(["cluster_overview"], user="admin", trino=live_trino, db=db) as c:
                summary = await c.get("/api/v1/cluster_overview/summary")
                assert summary.status_code == 200, summary.text
                assert summary.json()["version"] == "484"

                live = await c.get("/api/v1/cluster_overview/queries/live")
                assert live.status_code == 200
                assert qid in [i["query_id"] for i in live.json()["items"]], live.json()

                bad = await c.post("/api/v1/cluster_overview/queries/bad%3Bid/kill")
                assert bad.status_code == 400

                kill = await c.post(f"/api/v1/cluster_overview/queries/{qid}/kill")
                assert kill.status_code == 200, kill.text

            for _ in range(20):
                info = await live_trino.get_query_info(qid, user="admin")
                if info and info.get("state") in ("FAILED", "FINISHED"):
                    break
                await asyncio.sleep(0.5)
            assert info and info["state"] == "FAILED"
    finally:
        if qid:
            await live_trino.cancel(qid)
