"""Against the running stack. Needs the API on :8700 with an admin user."""

from __future__ import annotations

import os

import httpx
import pytest

API = os.environ.get("STARKEY_API_URL", "http://localhost:8700")
BASE = "/api/v1/catalog_explorer"
SCHEMA = "scratch_catalog_explorer"
pytestmark = pytest.mark.integration


async def test_tree_live():
    async with httpx.AsyncClient(base_url=API, timeout=60) as c:
        r = await c.get(f"{BASE}/tree")
        if r.status_code == 404:
            pytest.skip("catalog_explorer not loaded in the running API")
        names = {x["name"] for x in r.json()["catalogs"]}
        assert {"iceberg", "postgres", "tpch", "tpcds", "memory", "jmx", "system"} <= names


async def test_ddl_round_trip_live():
    admin = os.environ.get("STARKEY_TEST_ADMIN", "admin")
    h = {"X-Starkey-User": admin}
    async with httpx.AsyncClient(base_url=API, timeout=120, headers=h) as c:
        if (await c.get(f"{BASE}/tree")).status_code == 404:
            pytest.skip("catalog_explorer not loaded in the running API")
        await c.delete(f"{BASE}/table/iceberg/{SCHEMA}/t2", params={"confirm": "t2"})
        await c.delete(f"{BASE}/table/iceberg/{SCHEMA}/t1", params={"confirm": "t1"})
        await c.delete(f"{BASE}/schemas/iceberg/{SCHEMA}", params={"confirm": SCHEMA})
        r = await c.post(f"{BASE}/schemas", json={"catalog": "iceberg", "schema": SCHEMA})
        if r.status_code == 403:
            pytest.skip("test user is not an admin")
        assert r.status_code == 200, r.text
        try:
            r = await c.post(f"{BASE}/ctas", json={"catalog": "iceberg", "schema": SCHEMA, "table": "t1",
                                                  "sql": "SELECT nationkey, name FROM tpch.tiny.nation"})
            assert r.status_code == 200, r.text
            r = await c.put(f"{BASE}/table/iceberg/{SCHEMA}/t1/columns/name/comment", json={"comment": "nm"})
            assert r.status_code == 200
            d = (await c.get(f"{BASE}/table/iceberg/{SCHEMA}/t1")).json()
            assert d["is_iceberg"] and any(x["comment"] == "nm" for x in d["columns"])
            m = (await c.post(f"{BASE}/maintenance", json={"catalog": "iceberg", "schema": SCHEMA, "table": "t1",
                                                           "action": "optimize"})).json()
            assert m["error"] is None
            m = (await c.post(f"{BASE}/maintenance", json={"catalog": "iceberg", "schema": SCHEMA, "table": "t1",
                                                           "action": "expire_snapshots",
                                                           "params": {"retention_threshold": "0d"}})).json()
            assert m["error"] is not None
            r = await c.post(f"{BASE}/table/iceberg/{SCHEMA}/t1/rename", json={"new_name": "t2", "confirm": "t1"})
            assert r.status_code == 200, r.text
            r = await c.delete(f"{BASE}/schemas/iceberg/{SCHEMA}", params={"confirm": SCHEMA})
            assert r.status_code == 409
        finally:
            await c.delete(f"{BASE}/table/iceberg/{SCHEMA}/t2", params={"confirm": "t2"})
            await c.delete(f"{BASE}/table/iceberg/{SCHEMA}/t1", params={"confirm": "t1"})
            r = await c.delete(f"{BASE}/schemas/iceberg/{SCHEMA}", params={"confirm": SCHEMA})
        assert r.status_code == 200, r.text
