"""explorer_search unit tests: pure helpers, crawl mapping, reindex bookkeeping and HTTP routes (FakeDb/FakeTrino)."""

from __future__ import annotations

import pytest

from console_api.core.deps import User
from console_api.features.explorer_search import service
from console_api.testing import FakeDb, app_client, make_ctx
from console_api.testing.trino import FakeTrino

BASE = "/api/v1/explorer_search"


def test_parse_types_accepts_subset_and_rejects_unknown():
    assert service.parse_types(None) is None
    assert service.parse_types("") is None
    assert service.parse_types("Table, column,table") == ["table", "column"]
    with pytest.raises(ValueError):
        service.parse_types("table,bogus")


def test_tsquery_is_prefix_over_alnum_tokens_only():
    assert service.tsquery_for("cust nat") == "cust:* & nat:*"
    assert service.tsquery_for("orders_v2") == "orders:* & v2:*"
    assert service.tsquery_for("'); drop table x;--") == "drop:* & table:* & x:*"
    assert service.tsquery_for("___") is None


def test_like_pattern_escapes_wildcards():
    assert service._like("a_b%c\\d") == "%a\\_b\\%c\\\\d%"


def test_positional_rewrite_repeats_and_keeps_percent_percent():
    sql, args = service._positional(
        "SELECT 1 WHERE a ILIKE %(like)s AND b %% %(q)s AND score > %(q)s",
        {"like": "%x%", "q": "x"},
    )
    assert sql == "SELECT 1 WHERE a ILIKE %s AND b %% %s AND score > %s"
    assert args == ("%x%", "x", "x")


def test_object_rows_maps_tables_views_columns_and_skips_meta_and_system_schemas():
    tables = [
        ["sales", "orders", "BASE TABLE"],
        ["sales", "v_orders", "VIEW"],
        ["sales", "orders$snapshots", "BASE TABLE"],
        ["information_schema", "tables", "BASE TABLE"],
    ]
    comments = [["sales", "orders", "one row per order"]]
    columns = [
        ["sales", "orders", "Nation_Key", "fk to nation"],
        ["sales", "orders$snapshots", "committed_at", None],
        ["sales", "ghost", "x", None],
    ]
    rows = service._object_rows("Iceberg", tables, comments, columns)
    assert ("table", "iceberg.sales.orders", "orders", "", "one row per order") in rows
    assert ("view", "iceberg.sales.v_orders", "v_orders", "", "") in rows
    assert ("column", "iceberg.sales.orders", "nation_key", "nation_key", "fk to nation") in rows
    assert len(rows) == 3  # meta table, information_schema and the orphan column are dropped


def test_object_rows_skips_system_and_console_internal_schemas_in_any_catalog():
    tables = [["system", "iceberg_tables", "BASE TABLE"], ["console_meta", "workflow_runs", "BASE TABLE"],
              ["sales", "orders", "BASE TABLE"]]
    columns = [["system", "iceberg_tables", "c", None], ["sales", "orders", "id", None]]
    rows = service._object_rows("iceberg", tables, [], columns)
    assert {r[1] for r in rows} == {"iceberg.sales.orders"}


async def test_reindex_purges_stored_system_rows_and_filters_crawl_sql():
    db = FakeDb()
    db.when(r"to_regclass\('query_editor_saved'\)", [{"ok": False}])
    trino = FakeTrino()
    trino.when(r"system\.metadata\.catalogs", ["catalog_name"], [["iceberg"]])
    trino.when(r"information_schema\.tables", ["a", "b", "c"], [])
    trino.when(r"information_schema\.columns", ["a", "b", "c", "d"], [])
    trino.when(r"system\.metadata\.table_comments", ["a", "b", "c"], [])
    await service.reindex(make_ctx(db=db, trino=trino))
    sql = next(c["sql"] for c in trino.calls if "information_schema.tables" in c["sql"])
    assert "'system'" in sql and "'console_meta'" in sql
    purge = db.calls(r"strpos\(fqn")
    assert purge and "system" in purge[0][1][1] and "system" in purge[0][1][2]


def test_object_rows_dedupes_on_primary_key():
    tables = [["s", "t", "BASE TABLE"], ["s", "t", "BASE TABLE"]]
    rows = service._object_rows("c", tables, [], [])
    assert len(rows) == 1


async def test_reindex_skips_system_catalogs_and_keeps_failed_catalog_rows():
    db = FakeDb()
    db.when(r"to_regclass\('query_editor_saved'\)", [{"ok": False}])
    db.when(r"FROM explorer_search_index WHERE object_type = ANY", [])
    trino = FakeTrino()
    trino.when(r"system\.metadata\.catalogs", ["catalog_name"], [["system"], ["jmx"], ["iceberg"], ["broken"]])
    trino.when(
        r"\"iceberg\"\.information_schema\.tables",
        ["table_schema", "table_name", "table_type"],
        [["sales", "nation", "BASE TABLE"]],
    )
    trino.when(
        r"\"iceberg\"\.information_schema\.columns",
        ["table_schema", "table_name", "column_name", "comment"],
        [["sales", "nation", "n_name", ""]],
    )
    trino.when(r"system\.metadata\.table_comments", ["schema_name", "table_name", "comment"], [])
    trino.when(r"\"broken\"\.information_schema\.tables", error="catalog is offline")
    ctx = make_ctx(db=db, trino=trino)

    stats = await service.reindex(ctx)

    assert stats["catalogs"]["iceberg"] == {"tables": 1, "columns": 1, "written": 2}
    assert stats["errors"] == {"broken": "catalog is offline"}
    assert "system" not in stats["catalogs"] and "jmx" not in stats["catalogs"]
    # every crawl query is internal and runs as the Trino Console service user
    crawl = [c for c in trino.calls if "information_schema" in c["sql"]]
    assert crawl and all(c["source"] == "console-internal" for c in crawl)
    # vanished-row deletes never touch the failed catalog's prefix
    deletes = db.calls(r"starts_with\(fqn")
    assert [args[1] for _, args in deletes] == ["iceberg."]
    # the catalog-level sweep keeps every listed catalog, including the failed one
    sweep = db.calls(r"NOT \(split_part")
    assert sweep and sweep[0][1][1] == ["broken", "iceberg", "jmx", "system"]


async def test_reindex_refuses_empty_catalog_listing_instead_of_wiping():
    db = FakeDb()
    trino = FakeTrino()
    trino.when(r"system\.metadata\.catalogs", ["catalog_name"], [])
    with pytest.raises(service.CrawlError):
        await service.reindex(make_ctx(db=db, trino=trino))
    assert db.calls("DELETE") == []


async def test_search_route_ranks_via_sql_and_maps_rows():
    db = FakeDb()
    db.when(r"to_regclass\('usage_popularity'\)", [{"ok": True}])
    db.when(r"to_regclass\('query_editor_saved'\)", [{"ok": True}])
    db.when(
        r"FROM explorer_search_index i",
        [
            {
                "object_type": "column",
                "fqn": "iceberg.sales.nation",
                "name": "n_nationkey",
                "column_name": "n_nationkey",
                "comment": "",
                "updated_at": None,
                "reads_30d": 3,
                "score": 1.23456,
                "saved_sql": None,
                "saved_catalog": None,
                "saved_schema": None,
                "total_count": 1,
            }
        ],
    )
    async with app_client(["explorer_search"], db=db, user="alice") as client:
        r = await client.get(BASE + "/", params={"q": "nation", "types": "table,column", "limit": 5})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 1
    assert body["items"][0]["fqn"] == "iceberg.sales.nation"
    assert body["items"][0]["score"] == 1.2346
    sql, args = db.calls(r"FROM explorer_search_index i")[0]
    assert "usage_popularity" in sql and "query_editor_saved" in sql
    assert args[-2:] == (5, 0) and "alice" in args  # limit, offset last; caller visible for private saved rows


async def test_search_route_validates_input():
    async with app_client(["explorer_search"], db=FakeDb(), user="alice") as client:
        assert (await client.get(BASE + "/", params={"q": "x", "types": "nope"})).status_code == 400
        assert (await client.get(BASE + "/", params={"q": ""})).status_code == 422
        assert (await client.get(BASE + "/", params={"q": "x", "limit": 500})).status_code == 422


async def test_search_without_usage_or_saved_tables_still_answers():
    db = FakeDb()  # to_regclass answers nothing -> treated as absent
    async with app_client(["explorer_search"], db=db, user="alice") as client:
        r = await client.get(BASE + "/", params={"q": "orders"})
    assert r.status_code == 200 and r.json() == {"items": [], "total": 0, "offset": 0}
    sql, _ = db.calls(r"FROM explorer_search_index i")[0]
    assert "usage_popularity" not in sql and "query_editor_saved" not in sql


async def test_reindex_route_is_admin_only():
    trino = FakeTrino()
    trino.when(r"system\.metadata\.catalogs", ["catalog_name"], [["iceberg"]])
    async with app_client(["explorer_search"], db=FakeDb(), trino=trino, user="alice") as client:
        assert (await client.post(BASE + "/reindex")).status_code == 403
    async with app_client(["explorer_search"], db=FakeDb(), trino=trino, user="admin") as client:
        r = await client.post(BASE + "/reindex")
    assert r.status_code == 200, r.text
    # the crawl queries are unscripted here, so the catalog is crawled and reports zero objects
    assert set(r.json()["catalogs"]) == {"iceberg"}


def test_user_type_is_importable():
    # keeps the deps import honest for route typing helpers
    assert User is not None


def test_parse_query_extracts_filters_and_free_text():
    text, f = service.parse_query('customer tag:contains_pii owner:alice team:"data eng" domain:sales')
    assert text == "customer"
    assert f == {"tag": ["contains_pii"], "owner": ["alice"], "team": ["data eng"], "domain": ["sales"]}
    assert service.parse_query("plain words") == ("plain words", {})
    assert service.parse_query("tag:pii") == ("", {"tag": ["pii"]})


async def test_filter_only_query_reads_gov_tags_and_pages():
    db = FakeDb()
    db.when(r"to_regclass\('gov_tags_tags'\)", [{"ok": True}])
    db.when(r"to_regclass\('gov_tags_contacts'\)", [{"ok": True}])
    async with app_client(["explorer_search"], db=db, user="alice") as client:
        r = await client.get(BASE + "/", params={"q": "tag:contains_pii owner:Bob", "limit": 10, "offset": 20})
    assert r.status_code == 200 and r.json()["offset"] == 20
    sql, args = db.calls(r"FROM explorer_search_index i")[0]
    assert "gov_tags_tags x" in sql and "gov_tags_contacts x" in sql and "OFFSET" in sql
    assert "contains_pii" in args and "bob" in args and args[-2:] == (10, 20)
    assert "i.name ILIKE %s" not in sql  # no free-text match clause


async def test_filters_match_nothing_when_gov_tags_absent():
    db = FakeDb()
    async with app_client(["explorer_search"], db=db, user="alice") as client:
        await client.get(BASE + "/", params={"q": "tag:pii"})
    sql, _ = db.calls(r"FROM explorer_search_index i")[0]
    assert "AND false" in sql


async def test_ranking_boosts_certified_and_demotes_legacy():
    db = FakeDb()
    db.when(r"to_regclass\('gov_tags_tags'\)", [{"ok": True}])
    db.when(r"to_regclass\('gov_tags_contacts'\)", [{"ok": True}])
    async with app_client(["explorer_search"], db=db, user="alice") as client:
        await client.get(BASE + "/", params={"q": "orders"})
    sql, _ = db.calls(r"FROM explorer_search_index i")[0]
    assert "'certified'" in sql and "_legacy" in sql
