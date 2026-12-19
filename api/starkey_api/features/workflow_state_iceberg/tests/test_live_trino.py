"""Live check against the shared Trino/Iceberg stack, in the scratch schema iceberg.scratch_workflow_state_iceberg."""

from __future__ import annotations

import asyncio
import os
import socket
from datetime import UTC, datetime
from typing import Any

import pytest

from starkey_api.core.trino import TrinoClient
from starkey_api.features.jobs import service as jobs
from starkey_api.features.jobs.registry_api import JobsService
from starkey_api.features.workflow_state_iceberg import service, store, sync
from starkey_api.testing import make_ctx

SCRATCH = "scratch_workflow_state_iceberg"
TRINO_URL = os.environ.get("STARKEY_TEST_TRINO_URL", "http://localhost:8080")


def _trino_up() -> bool:
    try:
        with socket.create_connection(("localhost", 8080), timeout=0.5):
            return True
    except OSError:
        return False


pytestmark = [
    pytest.mark.pg_features("jobs", "dags", "managed_mv", "workflow_state_iceberg"),
    pytest.mark.skipif(not _trino_up(), reason="Trino not reachable on localhost:8080"),
]


async def test_mirror_time_travel_import_and_optimize(pg_db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store, "SCHEMA", SCRATCH)
    monkeypatch.setattr(sync, "_ready", False)
    trino = TrinoClient(TRINO_URL)
    ctx = make_ctx(db=pg_db, trino=trino, admins="admin", env="scratch")
    ctx.registry.register("service", "jobs", JobsService(ctx))
    try:
        await jobs.create_job(ctx, {"name": "etl", "statements": [{"kind": "sql", "sql": "SELECT 1"}]}, "alice")
        await sync.sync_once(ctx)
        await asyncio.sleep(1.5)
        between = datetime.now(UTC)
        await asyncio.sleep(1.5)
        await jobs.update_job(ctx, "etl", {"statements": [{"kind": "sql", "sql": "SELECT 2"}]})
        await sync.sync_once(ctx)
        # restart: another cycle writes nothing new
        sync._ready = False
        await sync.sync_once(ctx)

        now = await service.history(ctx, "etl")
        assert [i["version"] for i in now["items"]] == [1, 2]
        old = await service.history(ctx, "etl", as_of=between.isoformat())
        assert [i["version"] for i in old["items"]] == [1]
        assert old["items"][0]["definition"]["statements"][0]["sql"] == "SELECT 1"

        # wipe local state and restore from Iceberg
        h = {i["version"]: i["content_hash"] for i in now["items"]}
        await pg_db.execute("DELETE FROM jobs_jobs")
        await pg_db.execute("DELETE FROM workflow_state_iceberg_seen")
        res = await service.import_definitions(ctx)
        assert res["errors"] == [] and [c["workflow_id"] for c in res["created"]] == ["etl"]
        sync._ready = False
        await sync.sync_once(ctx)
        again = await service.history(ctx, "etl")
        assert {i["version"]: i["content_hash"] for i in again["items"]} == h

        assert all(i["ok"] for i in (await service.maintain(ctx))["items"])
    finally:
        for t in ("workflow_definitions", "workflow_runs"):
            await trino.execute(f'DROP TABLE IF EXISTS "iceberg"."{SCRATCH}"."{t}"', source="starkey-internal")
        await trino.execute(f'DROP SCHEMA IF EXISTS "iceberg"."{SCRATCH}"', source="starkey-internal")
        await trino.aclose()
