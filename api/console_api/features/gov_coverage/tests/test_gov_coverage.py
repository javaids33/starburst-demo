"""Unit tests for gov_coverage: pure evaluation, summary, gaps, API and fill. FakeDb, no network."""

from __future__ import annotations

from console_api.features.gov_coverage.service import evaluate, gaps, summarize
from console_api.testing import FakeDb, app_client

OBJECTS = [
    {"fqn": "iceberg.demo.t", "catalog": "iceberg", "schema_name": "demo", "table_name": "t",
     "trino_comment": "orders table"},
    {"fqn": "iceberg.demo.u", "catalog": "iceberg", "schema_name": "demo", "table_name": "u",
     "trino_comment": None},
    {"fqn": "iceberg.sales.s", "catalog": "iceberg", "schema_name": "sales", "table_name": "s",
     "trino_comment": "  "},
    {"fqn": "hive.raw.r", "catalog": "hive", "schema_name": "raw", "table_name": "r", "trino_comment": None},
]
CONTACTS = [
    {"fqn": "iceberg.demo", "owner": "alice", "team": "data", "oncall": None, "support_channel": "#demo"},
    {"fqn": "iceberg.demo.u", "owner": "bob", "team": None, "oncall": "", "support_channel": None},
]
TAGS = [
    {"fqn": "iceberg.demo", "key": "sensitivity", "value": "pii"},
    {"fqn": "iceberg.demo.t", "key": "description", "value": "curated orders"},
    {"fqn": "iceberg.sales.s", "key": "sensitivity", "value": "public"},
]


def _by(rows):
    return {r["fqn"]: r for r in rows}


def test_evaluate_applies_inheritance_and_fallbacks():
    rows = _by(evaluate(OBJECTS, CONTACTS, TAGS))
    t = rows["iceberg.demo.t"]
    assert t["owner"] == "alice"  # inherited from schema
    assert t["oncall"] is None and t["support_channel"] == "#demo"
    assert t["sensitivity"] == "pii"  # inherited from schema tag
    assert t["description"] == "curated orders"  # tag wins over trino comment
    u = rows["iceberg.demo.u"]
    assert u["owner"] == "bob"  # own contact wins over schema
    assert u["team"] == "data"  # own team is missing, so the schema value is inherited
    assert u["description"] is None  # no tag and no trino comment
    assert rows["iceberg.sales.s"]["description"] is None  # blank trino comment is missing
    assert rows["iceberg.sales.s"]["sensitivity"] == "public"  # 'public' is still a decision
    assert rows["hive.raw.r"]["owner"] is None


def test_evaluate_trino_comment_fallback_for_description():
    rows = _by(evaluate([OBJECTS[1]], [], []))
    assert rows["iceberg.demo.u"]["description"] is None  # no comment, no tag
    rows = _by(evaluate([OBJECTS[0]], [], []))
    assert rows["iceberg.demo.t"]["description"] == "orders table"


def test_summary_percentages_per_schema_and_catalog():
    rows = evaluate(OBJECTS, CONTACTS, TAGS)
    s = summarize(rows)
    assert s["fields"] == ["owner", "team", "oncall", "support_channel", "description", "sensitivity"]
    assert s["total"]["tables"] == 4
    by_schema = {i["schema_fqn"]: i for i in s["items"]}
    demo = by_schema["iceberg.demo"]
    assert demo["tables"] == 2
    assert demo["covered"]["owner"] == 2 and demo["pct"]["owner"] == 100.0
    assert demo["covered"]["team"] == 2 and demo["pct"]["team"] == 100.0  # both inherit the schema team
    assert demo["covered"]["sensitivity"] == 2
    assert demo["covered"]["description"] == 1  # t has a tag; u has neither tag nor comment
    raw = by_schema["hive.raw"]
    assert raw["pct"]["owner"] == 0.0 and raw["overall_pct"] == 0.0
    cat = {c["catalog"]: c for c in s["catalogs"]}
    assert cat["hive"]["tables"] == 1 and cat["iceberg"]["tables"] == 3
    assert s["total"]["overall_pct"] == round(100.0 * sum(s["total"]["covered"].values()) / (4 * 6), 1)


def test_summary_empty_scope_is_all_zero():
    s = summarize([])
    assert s["total"]["tables"] == 0 and s["total"]["overall_pct"] == 0.0 and s["items"] == []


def test_gaps_filter_by_schema_catalog_and_field():
    rows = evaluate(OBJECTS, CONTACTS, TAGS)
    owner_gaps = gaps(rows, "owner")
    assert [g["fqn"] for g in owner_gaps] == ["hive.raw.r", "iceberg.sales.s"]
    assert gaps(rows, "owner", schema="iceberg.sales")[0]["fqn"] == "iceberg.sales.s"
    assert [g["fqn"] for g in gaps(rows, "owner", schema="sales")] == ["iceberg.sales.s"]
    assert [g["fqn"] for g in gaps(rows, "team", catalog="iceberg")] == ["iceberg.sales.s"]
    assert gaps(rows, "owner", schema="iceberg.demo") == []


async def test_summary_endpoint_uses_inventory_contacts_and_tags():
    db = (
        FakeDb()
        .when(r"FROM gov_inventory_objects", OBJECTS)
        .when(r"FROM gov_tags_contacts", CONTACTS)
        .when(r"FROM gov_tags_tags", TAGS)
    )
    async with app_client(["gov_inventory", "gov_tags", "gov_coverage"], db=db, user="alice") as c:
        r = await c.get("/api/v1/gov_coverage/summary")
        assert r.status_code == 200
        body = r.json()
        assert body["total"]["tables"] == 4
        assert {i["schema_fqn"] for i in body["items"]} == {"iceberg.demo", "iceberg.sales", "hive.raw"}
        scoped = await c.get("/api/v1/gov_coverage/summary", params={"catalog": "hive"})
        assert scoped.status_code == 200
    assert any("catalog = %s" in sql and args[1] == "hive" for sql, args in db.calls("gov_inventory_objects"))


async def test_gaps_endpoint_filters_and_validates():
    db = (
        FakeDb()
        .when(r"FROM gov_inventory_objects", OBJECTS)
        .when(r"FROM gov_tags_contacts", CONTACTS)
        .when(r"FROM gov_tags_tags", TAGS)
    )
    async with app_client(["gov_inventory", "gov_tags", "gov_coverage"], db=db, user="alice") as c:
        r = await c.get("/api/v1/gov_coverage/gaps", params={"missing": "owner", "schema": "iceberg.sales"})
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 1 and body["items"][0]["fqn"] == "iceberg.sales.s" and body["missing"] == "owner"
        r = await c.get("/api/v1/gov_coverage/gaps", params={"missing": "team"})
        assert r.json()["total"] == 2
        bad = await c.get("/api/v1/gov_coverage/gaps", params={"missing": "color"})
        assert bad.status_code == 422


async def test_fill_requires_admin_and_reports_absent_features():
    db = FakeDb()
    async with app_client(["gov_inventory", "gov_tags", "gov_coverage"], db=db, user="alice") as c:
        r = await c.post("/api/v1/gov_coverage/gaps/fill", json={"fqns": ["iceberg.demo.t"]})
        assert r.status_code == 403
    async with app_client(["gov_inventory", "gov_tags", "gov_coverage"], db=db, user="admin",
                          admins="admin") as c:
        r = await c.post("/api/v1/gov_coverage/gaps/fill", json={"fqns": ["Iceberg.Demo.T"]})
        assert r.status_code == 200
        body = r.json()
        assert body["fqns"] == ["iceberg.demo.t"]
        assert body["features"]["gov_owner_inference"]["status"] == "not installed"
        assert body["features"]["gov_ai_fill"]["status"] == "not installed"
        bad = await c.post("/api/v1/gov_coverage/gaps/fill", json={"fqns": ["a..b"]})
        assert bad.status_code == 422
        empty = await c.post("/api/v1/gov_coverage/gaps/fill", json={"fqns": []})
        assert empty.status_code == 422


async def test_load_rows_scopes_views_backing_tables_and_sample_catalogs():
    from console_api.features.gov_coverage import service

    seen: list[tuple] = []

    class Db:
        async def fetch(self, sql, *args):
            seen.append((sql, args))
            return []

    class C:
        db = Db()

    await service.load_rows(C())
    sql, args = seen[0]
    assert "'view'" in sql and "'table'" in sql
    assert args[0] == r"__v[0-9]+$"
    assert args[1] is None and "tpch" in args[2] and "tpcds" in args[2]
    seen.clear()
    await service.load_rows(C(), "TPCH")
    assert seen[0][1][1] == "tpch" and seen[0][1][3] == "tpch"
    import re
    assert re.search(args[0], "exec_kpi__v5") and not re.search(args[0], "exec_kpi")
