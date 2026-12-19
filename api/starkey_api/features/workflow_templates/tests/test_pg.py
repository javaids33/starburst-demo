"""Integration with real Postgres (pg_db fixture; set STARKEY_TEST_DATABASE_URL). Jobs API is loaded alongside."""

from __future__ import annotations

from typing import Any

import pytest

from starkey_api.testing.db import app_client, make_ctx
from starkey_api.testing.trino import FakeTrino

pytestmark = pytest.mark.pg_features("jobs", "workflow_templates")


def _client(ctx: Any, user: str = "admin") -> Any:
    return app_client(["jobs", "workflow_templates"], ctx=ctx, user=user, run_migrations=False)


async def test_seeds_are_loaded_by_migration(pg_db: Any) -> None:
    ctx = make_ctx(db=pg_db, trino=FakeTrino(), admins="admin")
    async with _client(ctx) as c:
        listing = (await c.get("/api/v1/workflow_templates/templates")).json()
    assert listing["total"] == 5
    assert {t["id"] for t in listing["items"]} == {
        "incremental_watermark_load",
        "dedupe_latest_per_key",
        "daily_snapshot",
        "iceberg_maintenance",
        "ctas_aggregate",
    }


async def test_instantiate_records_template_id_on_job(pg_db: Any) -> None:
    trino = FakeTrino().when("information_schema.tables", rows=[["orders"]])
    ctx = make_ctx(db=pg_db, trino=trino, admins="admin")
    async with _client(ctx, "admin") as c:
        r = await c.post(
            "/api/v1/workflow_templates/templates/iceberg_maintenance/instantiate",
            json={"name": "orders_maint", "team": "growth", "params": {"table": "iceberg.scratch_wt.orders"}},
        )
        assert r.status_code == 201, r.text
        jid = r.json()["id"]
        job = (await c.get(f"/api/v1/jobs/jobs/{jid}")).json()
        assert job["template_id"] == "iceberg_maintenance"
        assert job["team"] == "growth"
        assert [s["sql"] for s in job["statements"]][0] == "ALTER TABLE ${table} EXECUTE optimize"
        # bad identifiers never reach the jobs table
        r = await c.post(
            "/api/v1/workflow_templates/templates/iceberg_maintenance/instantiate",
            json={"name": "bad", "params": {"table": 'iceberg.scratch_wt."orders"'}},
        )
        assert r.status_code == 422
        assert (await c.get("/api/v1/jobs/jobs/bad")).status_code == 404
    # the job params pin the table, so a run renders the same identifier
    row = await pg_db.fetchrow("SELECT template_id FROM jobs_jobs WHERE name = %s", "orders_maint")
    assert row["template_id"] == "iceberg_maintenance"
