from __future__ import annotations

from typing import Any

import pytest

from console_api.testing.db import app_client
from console_api.testing.trino import FakeTrino

pytestmark = pytest.mark.pg_features("jobs", "schedules", "freshness", "lineage", "incidents", "managed_mv")

FEATS = ["jobs", "schedules", "freshness", "lineage", "incidents", "managed_mv"]
BODY = {
    "catalog": "iceberg", "schema": "marts", "name": "api_mv", "team": "data",
    "definition_sql": "SELECT nationkey FROM iceberg.tpch_raw.nation",
}
BASE = "/api/v1/managed_mv"


def _client(ctx: Any, user: str = "admin") -> Any:
    return app_client(FEATS, ctx=ctx, user=user, run_migrations=False)


async def test_crud_refresh_staleness(ctx: Any, drain: Any, trino: FakeTrino) -> None:
    async with _client(ctx) as c:
        feats = {f["id"]: f for f in (await c.get("/api/v1/features")).json()}
        assert feats["managed_mv"]["status"] == "ok", feats["managed_mv"]["error"]
        r = await c.post(f"{BASE}/mvs", json=BODY)
        assert r.status_code == 201, r.text
        mv = r.json()
        assert mv["fqn"] == "iceberg.marts.api_mv" and mv["job_id"]
        assert (await c.post(f"{BASE}/mvs", json=BODY)).status_code == 409
        bad = {**BODY, "name": "x", "definition_sql": "DROP TABLE t"}
        assert (await c.post(f"{BASE}/mvs", json=bad)).status_code == 422

        lst = (await c.get(f"{BASE}/mvs")).json()
        assert lst["total"] == 1 and (await c.get(f"{BASE}/mvs/")).status_code == 200

        r = await c.post(f"{BASE}/mvs/{mv['id']}/refresh")
        assert r.status_code == 202 and r.json()["run_id"]
        await drain(ctx)
        refs = (await c.get(f"{BASE}/mvs/{mv['id']}/refreshes")).json()
        assert refs["total"] == 1 and refs["items"][0]["state"] == "succeeded"
        st = (await c.get(f"{BASE}/mvs/{mv['id']}/staleness")).json()
        assert st["stale"] is False
        trino.when(r"\$snapshots", rows=[[999]])
        assert (await c.get(f"{BASE}/mvs/{mv['id']}/staleness")).json()["stale"] is True

        r = await c.put(f"{BASE}/mvs/{mv['id']}", json={"description": "new", "keep_versions": 3})
        assert r.status_code == 200 and r.json()["keep_versions"] == 3
        assert (await c.get(f"{BASE}/mvs/{mv['id']}")).json()["last_refreshed_at"] is not None
        assert (await c.get(f"{BASE}/mvs/999")).status_code == 404


async def test_delete_requires_admin(ctx: Any) -> None:
    async with _client(ctx, user="admin") as c:
        mv = (await c.post(f"{BASE}/mvs", json={**BODY, "name": "del_mv"})).json()
    async with _client(ctx, user="bob") as c:
        assert (await c.delete(f"{BASE}/mvs/{mv['id']}")).status_code == 403
        assert (await c.post(f"{BASE}/adopt-registry", json={"entries": []})).status_code == 403
    async with _client(ctx, user="admin") as c:
        assert (await c.delete(f"{BASE}/mvs/{mv['id']}")).status_code == 200
        assert (await c.get(f"{BASE}/mvs/{mv['id']}")).status_code == 404


async def test_adopt_registry_endpoint(ctx: Any) -> None:
    entries = [{"kind": "mv", "fqn": "iceberg.marts.mart_a", "sql": "SELECT 1 AS a", "depends_on": []}]
    async with _client(ctx) as c:
        r = await c.post(f"{BASE}/adopt-registry", json={"entries": entries})
        assert r.status_code == 200 and r.json()["adopted"] == ["iceberg.marts.mart_a"]


async def test_adopt_registry_reads_seed_file(ctx: Any) -> None:
    async with _client(ctx) as c:
        r = await c.post(f"{BASE}/adopt-registry")
        assert r.status_code == 200, r.text
        assert sorted(r.json()["adopted"]) == [
            "iceberg.marts.mart_customer_ltv", "iceberg.marts.mart_daily_revenue",
            "iceberg.marts.mart_slow", "iceberg.marts.mart_supplier_perf",
        ]


async def test_trust_block_in_list_and_detail(ctx: Any, drain: Any, trino: FakeTrino) -> None:
    async with _client(ctx) as c:
        mv = (await c.post(f"{BASE}/mvs", json={**BODY, "name": "trust_mv", "refresh_cron": "0 6 * * *"})).json()
        assert mv["trust"]["verdict"] == "stale" and "never refreshed" in mv["trust"]["reasons"]
        assert mv["trust"]["next_refresh_at"] is not None and mv["trust"]["next_refresh_source"]["type"] == "mv"
        await c.post(f"{BASE}/mvs/{mv['id']}/refresh")
        await drain(ctx)
        d = (await c.get(f"{BASE}/mvs/{mv['id']}")).json()
        assert d["trust"]["verdict"] == "trustworthy" and d["trust_verdict"] == "trustworthy", d["trust"]
        assert d["trust"]["serving_version"] == 1 and d["trust"]["summary"].startswith("Fresh, refreshed")
        trino.when(r"\$snapshots", rows=[[999]])
        d = (await c.get(f"{BASE}/mvs/{mv['id']}")).json()
        assert d["trust"]["verdict"] == "stale" and d["trust"]["sources_changed"] is True
        items = (await c.get(f"{BASE}/mvs", params={"deep": "true"})).json()["items"]
        row = next(i for i in items if i["id"] == mv["id"])
        assert row["trust_verdict"] == "stale"
        shallow = (await c.get(f"{BASE}/mvs")).json()["items"][0]
        assert shallow["trust"]["sources_changed"] is None
