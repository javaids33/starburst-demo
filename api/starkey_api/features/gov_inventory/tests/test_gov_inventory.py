"""Unit tests for gov_inventory: row building, crawl isolation, API. FakeTrino + FakeDb, no network."""

from __future__ import annotations

from datetime import UTC, datetime

from starkey_api.features.gov_inventory.service import (
    DROP_CATALOG_SQL,
    DROP_VANISHED_SQL,
    UPSERT_SQL,
    build_rows,
    crawl,
)
from starkey_api.testing import FakeDb, FakeTrino, app_client, make_ctx

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def _by_fqn(rows):
    return {r[0]: r for r in rows}


def test_build_rows_levels_types_and_comments():
    rows = build_rows(
        "Iceberg",
        schemas=["demo", "information_schema"],
        tables=[("demo", "t", "BASE TABLE"), ("demo", "v", "VIEW"), ("demo", "t$snapshots", "BASE TABLE")],
        columns=[("demo", "t", "nationkey", "bigint", ""), ("demo", "t", "name", "varchar", "the name"),
                 ("demo", "v", "x", "integer", None), ("demo", "ghost", "y", "integer", None)],
        table_comments={("demo", "t"): "orders  ", ("demo", "v"): "   "},
        crawled_at=NOW,
    )
    by = _by_fqn(rows)
    assert by["iceberg"][1] == "catalog"
    assert by["iceberg.demo"][1] == "schema"
    assert by["iceberg.demo.t"][1:] == ("table", "iceberg", "demo", "t", None, None, "orders  ", NOW)
    assert by["iceberg.demo.v"][1] == "view"
    assert by["iceberg.demo.v"][7] is None  # blank comment -> NULL
    assert by["iceberg.demo.t.nationkey"][6] == "bigint"
    assert by["iceberg.demo.t.name"][7] == "the name"
    assert by["iceberg.demo.t.nationkey"][7] is None  # empty column comment -> NULL
    assert "iceberg.demo.t$snapshots" not in by and "iceberg.demo.t" in by  # metadata tables skipped
    assert not any("information_schema" in k for k in by)
    assert "iceberg.demo.ghost.y" not in by  # column of an unknown relation is dropped
    assert all(len(r) == 9 for r in rows)


def test_build_rows_is_deterministic():
    args = dict(
        catalog="c", schemas=["b", "a"], tables=[("b", "z", "BASE TABLE"), ("a", "y", "BASE TABLE")],
        columns=[("a", "y", "k", "int", None)], table_comments={}, crawled_at=NOW,
    )
    assert build_rows(**args) == build_rows(**args)


def _catalog_trino(trino: FakeTrino, catalog: str, table_rows=None, col_rows=None):
    q = f'"{catalog}".information_schema'
    trino.when(rf"{q}\.schemata", ["schema_name"], [["demo"]])
    trino.when(rf"{q}\.tables", ["t", "n", "ty"], table_rows or [["demo", "t", "BASE TABLE"]])
    trino.when(rf"{q}\.columns", ["s", "t", "c", "d", "cm"], col_rows or [["demo", "t", "nationkey", "bigint", None]])
    trino.when(rf"system\.metadata\.table_comments.*catalog_name = '{catalog}'", ["s", "t", "cm"], [])


def _trino_with_two_catalogs() -> FakeTrino:
    trino = FakeTrino()
    trino.when(r"system\.metadata\.catalogs", ["catalog_name"],
               [["iceberg"], ["broken"], ["system"], ["jmx"]])
    _catalog_trino(trino, "iceberg")
    trino.when(r'"broken"\.information_schema', error="connector unavailable")
    return trino


async def test_crawl_isolates_failing_catalog_and_skips_excluded():
    db = FakeDb()
    ctx = make_ctx(db=db, trino=_trino_with_two_catalogs())
    summary = await crawl(ctx)
    by = {c.catalog: c for c in summary.catalogs}
    assert by["iceberg"].status == "ok" and by["iceberg"].objects == 4  # catalog, schema, table, column
    assert by["broken"].status == "failed" and "connector unavailable" in by["broken"].error
    assert by["system"].status == "skipped" and by["jmx"].status == "skipped"
    assert summary.status == "partial"
    assert len(db.calls(r"INSERT INTO gov_inventory_objects")) == 4
    # only the successful catalog is marked dropped-by-crawl; the failed one is left alone
    drops = db.calls(r"SET dropped = true\s+WHERE catalog")
    assert [args[0] for _, args in drops] == ["iceberg"]
    # vanished-catalog sweep sees every listed catalog, so failed ones are never flagged
    sweep = db.calls(r"catalog = ANY")
    assert sweep and set(sweep[0][1][0]) == {"iceberg", "broken", "system", "jmx"}


async def test_crawl_uses_internal_source_and_user():
    trino = _trino_with_two_catalogs()
    await crawl(make_ctx(db=FakeDb(), trino=trino))
    assert trino.calls and all(c["source"] == "starkey-internal" for c in trino.calls)
    assert all(c["user"] == "starkey" for c in trino.calls)


async def test_crawl_without_trino_reports_failed():
    summary = await crawl(make_ctx(db=FakeDb(), trino=None))
    assert summary.status == "failed" and summary.catalogs == []


async def test_crawl_rows_flagged_dropped_when_unseen():
    db = FakeDb()
    trino = FakeTrino()
    trino.when(r"system\.metadata\.catalogs", ["catalog_name"], [["iceberg"]])
    _catalog_trino(trino, "iceberg", table_rows=[], col_rows=[])
    summary = await crawl(make_ctx(db=db, trino=trino))
    assert summary.status == "ok"
    (_, args), = db.calls(r"SET dropped = true\s+WHERE catalog")
    assert args[0] == "iceberg" and args[1] == datetime.fromisoformat(summary.started_at)


async def test_api_list_filters_and_validation():
    db = FakeDb().when(r"count\(\*\)", [{"n": 1}]).when(
        r"ORDER BY fqn", [{"fqn": "iceberg.demo.t", "level": "table", "dropped": False}])
    async with app_client(["gov_tags", "gov_inventory"], db=db, user="alice") as c:
        r = await c.get("/api/v1/gov_inventory/objects", params={"level": "table", "catalog": "Iceberg", "q": "DEMO"})
        assert r.status_code == 200, r.text
        assert r.json()["total"] == 1 and r.json()["items"][0]["fqn"] == "iceberg.demo.t"
        count_sql, count_args = db.calls(r"count\(\*\)")[0]
        assert count_args == ("table", "iceberg", "demo")
        assert (await c.get("/api/v1/gov_inventory/objects/", params={"level": "bogus"})).status_code == 422


async def test_api_untagged_uses_view_and_refresh_runs_crawl():
    db = FakeDb().when(r"count\(\*\)", [{"n": 0}]).when(r"ORDER BY fqn", [])
    trino = _trino_with_two_catalogs()
    async with app_client(["gov_tags", "gov_inventory"], db=db, trino=trino, user="alice") as c:
        r = await c.get("/api/v1/gov_inventory/objects", params={"untagged": "true"})
        assert r.status_code == 200 and r.json() == {"items": [], "total": 0, "limit": 100, "offset": 0}
        assert any("FROM gov_inventory_untagged" in sql for sql, _ in db.executed)
        assert not any("FROM gov_inventory_objects" in sql for sql, _ in db.executed)
        r = await c.post("/api/v1/gov_inventory/refresh")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "partial"
        assert {x["catalog"]: x["status"] for x in body["catalogs"]}["broken"] == "failed"


def test_worker_interval_is_five_minutes():
    from starkey_api.features.gov_inventory.worker import INTERVAL_S

    assert INTERVAL_S == 300.0


def test_sql_constants_have_expected_shape():
    assert UPSERT_SQL.count("%s") == 9 and "ON CONFLICT (fqn)" in UPSERT_SQL
    assert DROP_CATALOG_SQL.count("%s") == 2 and DROP_VANISHED_SQL.count("%s") == 1


def test_catalog_row_is_lowercased_canonical_fqn():
    rows = build_rows("ICEBERG", [], [], [], {}, NOW)
    assert rows == [("iceberg", "catalog", "iceberg", None, None, None, None, None, NOW)]
