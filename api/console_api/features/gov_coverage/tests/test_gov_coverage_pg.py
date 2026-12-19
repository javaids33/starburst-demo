"""Behaviour against real Postgres (skipped without CONSOLE_TEST_DATABASE_URL). Seeds a fixture for the scorecard."""

from __future__ import annotations

import pytest

from console_api.testing import app_client, make_ctx

pytestmark = pytest.mark.pg_features("gov_tags", "gov_inventory", "gov_coverage")

OBJECTS = [
    ("iceberg", "demo", "t", "table", "orders"),
    ("iceberg", "demo", "u", "table", None),
    ("iceberg", "demo", "v", "view", "mv view"),  # logical views (MVs) are in scope
    ("iceberg", "demo", "u__v3", "table", None),  # MV backing table, excluded
    ("tpch", "tiny", "orders", "table", None),  # sample catalog, excluded by default
    ("hive", "raw", "r", "table", None),
]


async def _seed(db) -> None:
    await db.execute("DELETE FROM gov_tags_tags")
    await db.execute("DELETE FROM gov_tags_contacts")
    await db.execute("DELETE FROM gov_inventory_objects")
    for catalog, schema, table, level, comment in OBJECTS:
        fqn = f"{catalog}.{schema}.{table}"
        await db.execute(
            "INSERT INTO gov_inventory_objects (fqn, level, catalog, schema_name, table_name, trino_comment) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            fqn, level, catalog, schema, table, comment,
        )
    await db.execute(
        "INSERT INTO gov_inventory_objects (fqn, level, catalog, schema_name, table_name, dropped) "
        "VALUES ('iceberg.demo.gone', 'table', 'iceberg', 'demo', 'gone', true)"
    )
    await db.execute(
        "INSERT INTO gov_tags_contacts (fqn, owner, team) VALUES ('iceberg.demo', 'alice', 'data')"
    )
    await db.execute(
        "INSERT INTO gov_tags_tags (fqn, level, key, value) VALUES "
        "('iceberg.demo', 'table', 'sensitivity', 'pii'), ('iceberg.demo.u', 'table', 'description', 'users')"
    )


async def test_summary_matches_seeded_fixture(pg_db):
    await _seed(pg_db)
    async with app_client(["gov_inventory", "gov_tags", "gov_coverage"], ctx=make_ctx(db=pg_db),
                          user="alice") as c:
        body = (await c.get("/api/v1/gov_coverage/summary")).json()
        assert body["total"]["tables"] == 4  # dropped, backing and sample rows excluded; view counted
        demo = {i["schema_fqn"]: i for i in body["items"]}["iceberg.demo"]
        assert demo["tables"] == 3
        assert demo["pct"]["owner"] == 100.0 and demo["pct"]["team"] == 100.0
        assert demo["pct"]["sensitivity"] == 100.0  # inherited from the schema tag
        assert demo["pct"]["description"] == 100.0  # t has a trino comment, u has a description tag
        raw = {i["schema_fqn"]: i for i in body["items"]}["hive.raw"]
        assert raw["overall_pct"] == 0.0

        only_hive = (await c.get("/api/v1/gov_coverage/summary", params={"catalog": "hive"})).json()
        assert only_hive["total"]["tables"] == 1 and [i["catalog"] for i in only_hive["items"]] == ["hive"]

        tpch = (await c.get("/api/v1/gov_coverage/summary", params={"catalog": "tpch"})).json()
        assert tpch["total"]["tables"] == 1  # explicit catalog filter opts back in to sample catalogs

        gaps = (await c.get("/api/v1/gov_coverage/gaps", params={"missing": "owner", "schema": "iceberg.demo"})).json()
        assert gaps["total"] == 0  # owner is inherited from iceberg.demo for both tables
        team_gaps = (await c.get("/api/v1/gov_coverage/gaps", params={"missing": "team"})).json()
        assert [g["fqn"] for g in team_gaps["items"]] == ["hive.raw.r"]
