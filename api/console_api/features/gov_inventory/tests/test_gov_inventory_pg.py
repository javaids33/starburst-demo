"""Postgres-backed tests (skipped without CONSOLE_TEST_DATABASE_URL). Live Trino test needs CONSOLE_TEST_TRINO_URL."""

from __future__ import annotations

import os

import pytest

from console_api.features.gov_inventory.service import crawl
from console_api.testing import FakeTrino, app_client, make_ctx

pytestmark = pytest.mark.pg_features("gov_tags", "gov_inventory")


def _trino(tables: list[list[str]]) -> FakeTrino:
    t = FakeTrino()
    t.when(r"system\.metadata\.catalogs", ["catalog_name"], [["iceberg"]])
    t.when(r'"iceberg"\.information_schema\.schemata', ["schema_name"], [["demo"]])
    t.when(r'"iceberg"\.information_schema\.tables', ["s", "t", "ty"], tables)
    t.when(r'"iceberg"\.information_schema\.columns', ["s", "t", "c", "d", "cm"],
           [["demo", "t", "nationkey", "bigint", None], ["demo", "t", "name", "varchar", "the name"]])
    t.when(r"system\.metadata\.table_comments", ["s", "t", "cm"], [["demo", "t", "orders"]])
    return t


async def test_crawl_writes_and_flags_dropped(pg_db):
    ctx = make_ctx(db=pg_db, trino=_trino([["demo", "t", "BASE TABLE"], ["demo", "old", "BASE TABLE"]]))
    s1 = await crawl(ctx)
    assert s1.status == "ok"
    row = await pg_db.fetchrow("SELECT * FROM gov_inventory_objects WHERE fqn = 'iceberg.demo.t'")
    assert row["level"] == "table" and row["trino_comment"] == "orders" and row["dropped"] is False
    col = await pg_db.fetchrow("SELECT * FROM gov_inventory_objects WHERE fqn = 'iceberg.demo.t.name'")
    assert col["data_type"] == "varchar" and col["trino_comment"] == "the name" and col["table_name"] == "t"

    # second crawl without 'old': it is flagged dropped, 't' stays live
    ctx.trino = _trino([["demo", "t", "BASE TABLE"]])
    s2 = await crawl(ctx)
    assert s2.status == "ok"
    old = await pg_db.fetchrow("SELECT dropped FROM gov_inventory_objects WHERE fqn = 'iceberg.demo.old'")
    assert old["dropped"] is True
    t_row = await pg_db.fetchrow("SELECT dropped FROM gov_inventory_objects WHERE fqn = 'iceberg.demo.t'")
    assert t_row["dropped"] is False


async def test_failing_catalog_keeps_its_rows(pg_db):
    ctx = make_ctx(db=pg_db, trino=_trino([["demo", "t", "BASE TABLE"]]))
    await crawl(ctx)
    ctx.trino.when(r'"iceberg"\.information_schema\.tables', error="boom")
    s = await crawl(ctx)
    assert {c.catalog: c.status for c in s.catalogs} == {"iceberg": "failed"}
    row = await pg_db.fetchrow("SELECT dropped FROM gov_inventory_objects WHERE fqn = 'iceberg.demo.t'")
    assert row["dropped"] is False


async def test_untagged_view_and_api(pg_db):
    ctx = make_ctx(db=pg_db, trino=_trino([["demo", "t", "BASE TABLE"], ["demo", "u", "BASE TABLE"]]))
    await crawl(ctx)
    await pg_db.execute(
        "INSERT INTO gov_tags_tags (fqn, level, key, value, created_by) VALUES ('iceberg.demo.t', 'table', "
        "'domain', 'sales', 't')")
    await pg_db.execute(
        "INSERT INTO gov_tags_contacts (fqn, owner) VALUES ('iceberg.demo.u', 'alice')")
    untagged = {r["fqn"] for r in await pg_db.fetch("SELECT fqn FROM gov_inventory_untagged")}
    assert "iceberg.demo.t" not in untagged and "iceberg.demo.u" not in untagged
    assert "iceberg.demo.t.name" in untagged and "iceberg" in untagged

    async with app_client(["gov_tags", "gov_inventory"], ctx=make_ctx(db=pg_db, trino=None), user="alice") as c:
        r = await c.get("/api/v1/gov_inventory/objects", params={"untagged": "true", "level": "table"})
        assert r.status_code == 200 and r.json()["total"] == 0


async def test_cleared_contacts_row_counts_as_untagged(pg_db):
    ctx = make_ctx(db=pg_db, trino=_trino([["demo", "t", "BASE TABLE"], ["demo", "u", "BASE TABLE"]]))
    await crawl(ctx)
    await pg_db.execute(
        "INSERT INTO gov_tags_contacts (fqn, owner, team, oncall, support_channel, source) "
        "VALUES ('iceberg.demo.u', NULL, NULL, NULL, NULL, NULL)")
    untagged = {r["fqn"] for r in await pg_db.fetch("SELECT fqn FROM gov_inventory_untagged")}
    assert "iceberg.demo.u" in untagged
    await pg_db.execute("UPDATE gov_tags_contacts SET team = 'data' WHERE fqn = 'iceberg.demo.u'")
    untagged = {r["fqn"] for r in await pg_db.fetch("SELECT fqn FROM gov_inventory_untagged")}
    assert "iceberg.demo.u" not in untagged


@pytest.mark.skipif(not os.environ.get("CONSOLE_TEST_TRINO_URL"), reason="CONSOLE_TEST_TRINO_URL not set")
async def test_live_trino_iceberg_demo_t(pg_db):
    from console_api.core.trino import TrinoClient

    client = TrinoClient(os.environ["CONSOLE_TEST_TRINO_URL"])
    try:
        ctx = make_ctx(db=pg_db, trino=client)
        s = await crawl(ctx)
        assert "iceberg" in {c.catalog for c in s.catalogs}
        assert {c.catalog: c.status for c in s.catalogs}.get("system") == "skipped"
        t = await pg_db.fetchrow("SELECT level, dropped FROM gov_inventory_objects WHERE fqn = 'iceberg.demo.t'")
        assert t is not None and t["level"] == "table" and t["dropped"] is False
        col = await pg_db.fetchrow(
            "SELECT data_type FROM gov_inventory_objects WHERE fqn = 'iceberg.demo.t.nationkey'")
        assert col["data_type"] == "bigint"
    finally:
        await client.aclose()
