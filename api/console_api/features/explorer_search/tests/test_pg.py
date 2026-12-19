"""explorer_search against real Postgres (pg_db; skipped unless CONSOLE_TEST_DATABASE_URL is set).

Acceptance: 'nation' finds tables and columns; more-used ranks higher; a dropped table is gone after reindex;
2000 tables reindex in under 60 seconds; saved queries respect ownership and sharing.
"""

from __future__ import annotations

import time
from datetime import date, timedelta

import pytest

from console_api.features.explorer_search import service
from console_api.testing import make_ctx
from console_api.testing.trino import FakeTrino

pytestmark = pytest.mark.pg_features("explorer_search", "query_editor", "usage")

TABLES_HEADER = ["table_schema", "table_name", "table_type"]
COLS_HEADER = ["table_schema", "table_name", "column_name", "comment"]


def _trino(tables, columns, catalogs=("iceberg",)):
    trino = FakeTrino()
    trino.when(r"system\.metadata\.catalogs", ["catalog_name"], [[c] for c in catalogs])
    trino.when(r"information_schema\.tables", TABLES_HEADER, tables)
    trino.when(r"information_schema\.columns", COLS_HEADER, columns)
    trino.when(r"system\.metadata\.table_comments", ["schema_name", "table_name", "comment"], [])
    return trino


SALES_TABLES = [
    ["sales", "nation", "BASE TABLE"],
    ["sales", "orders", "BASE TABLE"],
    ["sales", "customers", "BASE TABLE"],
]
SALES_COLS = [
    ["sales", "nation", "n_nationkey", ""],
    ["sales", "orders", "nation_key", "customer's nation"],
    ["sales", "customers", "c_nation", ""],
]


async def _seed_usage(pg_db):
    today = date.today()
    rows = [
        (0, "iceberg.sales.orders", "alice", 2, 2000, 20, 0),
        (1, "iceberg.sales.orders", "bob", 1, 1000, 10, 0),
        (2, "iceberg.sales.customers", "alice", 1, 500, 5, 1),
    ]
    for days, fq, user, queries, b, r, failed in rows:
        await pg_db.execute(
            "INSERT INTO usage_table_daily (day, fqn, user_name, queries, bytes_read, rows_read, failed) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            today - timedelta(days=days),
            fq,
            user,
            queries,
            b,
            r,
            failed,
        )


async def test_nation_finds_tables_and_columns(pg_db):
    ctx = make_ctx(db=pg_db, trino=_trino(SALES_TABLES, SALES_COLS))
    stats = await service.reindex(ctx)
    assert stats["catalogs"]["iceberg"]["tables"] == 3
    res = await service.search(ctx, q="nation", user="alice", types=None, limit=20)
    kinds = {(i["object_type"], i["fqn"], i["column_name"]) for i in res["items"]}
    assert ("table", "iceberg.sales.nation", None) in kinds
    assert ("column", "iceberg.sales.nation", "n_nationkey") in kinds
    assert ("column", "iceberg.sales.orders", "nation_key") in kinds
    assert ("column", "iceberg.sales.customers", "c_nation") in kinds
    # the column comment is searchable too
    res = await service.search(ctx, q="customer", user="alice", types=["column"], limit=20)
    assert any(i["column_name"] == "nation_key" for i in res["items"])


async def test_more_used_tables_rank_higher(pg_db):
    await _seed_usage(pg_db)
    ctx = make_ctx(db=pg_db, trino=_trino(SALES_TABLES, SALES_COLS))
    await service.reindex(ctx)
    res = await service.search(ctx, q="sales", user="alice", types=["table"], limit=20)
    order = [i["fqn"] for i in res["items"]]
    assert order == ["iceberg.sales.orders", "iceberg.sales.customers", "iceberg.sales.nation"]
    assert res["items"][0]["reads_30d"] == 3
    assert res["items"][1]["reads_30d"] == 1


async def test_dropped_table_is_gone_after_reindex(pg_db):
    ctx = make_ctx(db=pg_db, trino=_trino(SALES_TABLES, SALES_COLS))
    await service.reindex(ctx)
    before = await service.search(ctx, q="nation", user="alice", types=["table"], limit=20)
    assert any(i["fqn"] == "iceberg.sales.nation" for i in before["items"])

    remaining = [t for t in SALES_TABLES if t[1] != "nation"]
    ctx2 = make_ctx(db=pg_db, trino=_trino(remaining, [c for c in SALES_COLS if c[1] != "nation"]))
    await service.reindex(ctx2)
    after = await service.search(ctx2, q="nation", user="alice", types=["table"], limit=20)
    assert not any(i["fqn"] == "iceberg.sales.nation" for i in after["items"])


async def test_saved_queries_follow_owner_and_sharing(pg_db):
    await pg_db.execute(
        "INSERT INTO query_editor_saved (owner, title, sql, shared) VALUES "
        "('alice', 'nation private', 'select 1', false),"
        "('bob', 'nation shared', 'select 2', true),"
        "('bob', 'nation bob-only', 'select 3', false)"
    )
    ctx = make_ctx(db=pg_db, trino=_trino(SALES_TABLES, SALES_COLS))
    await service.reindex(ctx)
    alice = await service.search(ctx, q="nation", user="alice", types=["saved"], limit=20)
    titles = {i["name"] for i in alice["items"]}
    assert titles == {"nation private", "nation shared"}
    shared = next(i for i in alice["items"] if i["name"] == "nation shared")
    assert shared["saved"]["sql"] == "select 2" and shared["saved_id"]
    carol = await service.search(ctx, q="nation", user="carol", types=["saved"], limit=20)
    assert {i["name"] for i in carol["items"]} == {"nation shared"}


async def test_reindex_of_two_thousand_tables_under_a_minute(pg_db):
    tables = [["sales", f"t_{i:04d}", "BASE TABLE"] for i in range(2000)]
    cols = [["sales", f"t_{i:04d}", f"c_{j}", ""] for i in range(2000) for j in range(10)]
    ctx = make_ctx(db=pg_db, trino=_trino(tables, cols))
    started = time.monotonic()
    stats = await service.reindex(ctx)
    elapsed = time.monotonic() - started
    assert stats["catalogs"]["iceberg"]["tables"] == 2000
    assert elapsed < 60, f"reindex took {elapsed:.1f}s"
    assert (await service.status(ctx))["counts"]["column"] == 20000
