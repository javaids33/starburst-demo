# ruff: noqa: E501
"""API tests on real Postgres (pg_db) with jobs, dags, managed_mv loaded."""

from __future__ import annotations

from typing import Any

import pytest

from console_api.testing.db import app_client

from .fixtures import build

pytestmark = pytest.mark.pg_features("jobs", "schedules", "freshness", "lineage", "incidents", "managed_mv", "dags",
                                     "import_dbt")
FEATS = ["jobs", "schedules", "freshness", "lineage", "incidents", "managed_mv", "dags", "import_dbt"]
BASE = "/api/v1/import_dbt"


def _client(ctx: Any, user: str = "alice") -> Any:
    return app_client(FEATS, ctx=ctx, user=user, run_migrations=False)


@pytest.mark.parametrize("version", ["v10", "v12"])
async def test_preview_matches_depends_on(ctx: Any, version: str) -> None:
    async with _client(ctx) as c:
        feats = {f["id"]: f for f in (await c.get("/api/v1/features")).json()}
        assert feats["import_dbt"]["status"] == "ok", feats["import_dbt"]["error"]
        r = await c.post(f"{BASE}/preview", json={"manifest": build(version)})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["schema_version"] == version and body["summary"]["managed_mvs"] == 3
        assert {"from": "stg_orders", "to": "int_order_totals"} in body["edges"]
        assert (await c.post(f"{BASE}/preview/", json={"manifest": build(version)})).status_code == 200


async def test_uncompiled_422(ctx: Any) -> None:
    async with _client(ctx) as c:
        r = await c.post(f"{BASE}/preview", json={"manifest": build("v12", compiled=False)})
        assert r.status_code == 422 and "dbt compile" in r.json()["detail"]
        assert (await c.post(f"{BASE}/preview", json={})).status_code == 422
        assert (await c.post(f"{BASE}/apply", json={"manifest": build("v12", compiled=False)})).status_code == 422


async def test_apply_creates_mvs_jobs_dag_and_conflicts(ctx: Any) -> None:
    async with _client(ctx) as c:
        r = await c.post(f"{BASE}/apply", json={"manifest": build("v12"), "team": "data"})
        assert r.status_code == 201, r.text
        out = r.json()
        assert len(out["created"]["mvs"]) == 3 and len(out["created"]["jobs"]) == 5
        dag = (await c.get(f"/api/v1/dags/dags/{out['dag_id']}")).json()
        nodes = {n["key"] for n in dag["nodes"]}
        assert nodes == {n["key"] for n in (await c.post(f"{BASE}/preview", json={"manifest": build()})).json()["dag"]["nodes"]}
        assert {(e["from"], e["to"]) for e in dag["edges"]} >= {("stg_orders", "customers")}
        mvs = (await c.get("/api/v1/managed_mv/mvs")).json()
        assert mvs["total"] == 3
        modes = {m["name"]: m["refresh_mode"] for m in mvs["items"]}
        assert modes["daily_orders"] == "append_incremental"
        batches = (await c.get(f"{BASE}/batches")).json()
        assert batches["total"] == 1 and batches["items"][0]["state"] == "applied"
        assert (await c.get(f"{BASE}/batches/{out['batch_id']}")).json()["created"]["dag"][0]["id"] == out["dag_id"]
        assert (await c.get(f"{BASE}/batches/not-a-uuid")).status_code == 404
        # a second apply conflicts and creates nothing new
        assert (await c.post(f"{BASE}/apply", json={"manifest": build("v12")})).status_code == 409
        pre = (await c.post(f"{BASE}/preview", json={"manifest": build()})).json()
        assert any("DAG dbt_jaffle" in x for x in pre["conflicts"])
        assert (await c.get("/api/v1/managed_mv/mvs")).json()["total"] == 3


async def test_apply_respects_team_write_grants(ctx: Any) -> None:
    class Rbac:
        async def check_writes(self, team: Any, statements: Any) -> list[str]:
            return ["iceberg.x.y"] if team == "locked" else []

    ctx.registry.register("service", "workflow_rbac", Rbac())
    async with _client(ctx) as c:
        r = await c.post(f"{BASE}/apply", json={"manifest": build("v12"), "team": "locked"})
        assert r.status_code == 422 and "grants" in r.text
