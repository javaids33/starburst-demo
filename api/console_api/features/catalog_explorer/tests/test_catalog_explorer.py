# ruff: noqa: E501
import importlib

import httpx
import pytest
from fastapi import FastAPI

from console_api.core.bus import EventBus
from console_api.core.context import Ctx
from console_api.core.deps import get_ctx
from console_api.core.registry import Registry
from console_api.core.settings import Settings
from console_api.features.catalog_explorer import FEATURE
from console_api.testing.trino import FakeTrino


@pytest.fixture
def fake():
    router_mod.clear_cache()
    return FakeTrino()


@pytest.fixture
async def client(fake):
    app = FastAPI()
    app.include_router(FEATURE.router, prefix="/api/v1/catalog_explorer")
    settings = Settings(admins="root") if "admins" in Settings.model_fields else Settings()
    ctx = Ctx(db=None, trino=fake, settings=settings, bus=EventBus(), registry=Registry())
    app.state.ctx = ctx
    app.dependency_overrides[get_ctx] = lambda: ctx
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


ROOT = {"X-Console-User": "root"}
BASE = "/api/v1/catalog_explorer"
router_mod = importlib.import_module("console_api.features.catalog_explorer.router")


def test_admin_configured():
    assert "root" in Settings(admins="root").admins_list


async def test_tree_levels_and_cache(client, fake):
    fake.when(r"system\.metadata\.catalogs", ["a", "b"], [["iceberg", "iceberg"], ["tpch", "tpch"]])
    j = (await client.get(f"{BASE}/tree")).json()
    assert j == {"catalogs": [{"name": "iceberg", "connector": "iceberg"}, {"name": "tpch", "connector": "tpch"}]}
    await client.get(f"{BASE}/tree")
    assert len(fake.calls) == 1  # cached
    fake.when(r"information_schema\.schemata", ["s"], [["demo"]])
    assert (await client.get(f"{BASE}/tree", params={"catalog": "iceberg"})).json() == {"schemas": ["demo"]}
    fake.when(r"information_schema\.tables", ["n", "t"], [["t", "BASE TABLE"], ["v", "VIEW"]])
    j = (await client.get(f"{BASE}/tree", params={"catalog": "iceberg", "schema": "demo"})).json()
    assert j == {"tables": [{"name": "t", "type": "TABLE"}, {"name": "v", "type": "VIEW"}]}
    assert fake.calls[-1]["source"] == "console-internal"


async def test_tree_bad_ident(client):
    r = await client.get(f"{BASE}/tree", params={"catalog": 'a"b'})
    assert r.status_code == 400


async def test_table_detail(client, fake):
    fake.when(r"information_schema\.tables", ["t"], [["BASE TABLE"]])
    fake.when(r"system\.metadata\.catalogs", ["c"], [["iceberg"]])
    fake.when(r"table_comments", ["c"], [["hello"]])
    fake.when(r"information_schema\.columns", ["a"] * 4, [["id", "integer", "NO", None], ["n", "varchar", "YES", "x"]])
    fake.when(r"SHOW CREATE TABLE", ["ddl"], [["CREATE TABLE t (...)"]])
    j = (await client.get(f"{BASE}/table/iceberg/demo/t")).json()
    assert j["type"] == "TABLE" and j["is_iceberg"] and j["comment"] == "hello" and j["ddl"].startswith("CREATE")
    assert j["last_refreshed"] is None
    assert j["columns"][0] == {"name": "id", "type": "integer", "nullable": False, "comment": None}


async def test_table_detail_hides_console_tail(client, fake):
    fake.when(r"information_schema\.tables", ["t"], [["BASE TABLE"]])
    fake.when(r"system\.metadata\.catalogs", ["c"], [["iceberg"]])
    fake.when(r"table_comments", ["c"], [['KPIs [console:{"mv":true,"last_refreshed":"2026-12-19T06:00:00+00:00"}]']])
    fake.when(r"information_schema\.columns", ["a"] * 4, [["n", "varchar", "YES", '[console:{"owner":"a"}]']])
    fake.when(r"SHOW CREATE TABLE", ["ddl"], [["CREATE TABLE t (...)"]])
    j = (await client.get(f"{BASE}/table/iceberg/demo/t")).json()
    assert j["comment"] == "KPIs"
    assert j["columns"][0]["comment"] is None
    assert j["last_refreshed"] == "2026-12-19T06:00:00+00:00"


async def test_table_detail_404(client, fake):
    fake.when(r"information_schema\.tables", ["t"], [])
    assert (await client.get(f"{BASE}/table/iceberg/demo/nope")).status_code == 404


async def test_column_comment_keeps_tail(client, fake):
    fake.when(r"information_schema\.tables", ["t"], [["BASE TABLE"]])
    fake.when(r"information_schema\.columns", ["a"] * 4, [["n", "varchar", "YES", 'old [console:{"owner":"a"}]']])
    r = await client.put(f"{BASE}/table/iceberg/demo/t/columns/n/comment", json={"comment": "it's new"})
    assert r.status_code == 200
    sql = fake.calls[-1]["sql"]
    assert sql.startswith('COMMENT ON COLUMN "iceberg"."demo"."t"."n" IS')
    assert "it''s new [console:{\"owner\":\"a\"}]" in sql
    assert fake.calls[-1]["source"] == "console-catalog_explorer"


async def test_table_and_view_comment(client, fake):
    fake.when(r"information_schema\.tables", ["t"], [["VIEW"]])
    fake.when(r"table_comments", ["c"], [[None]])
    r = await client.put(f"{BASE}/table/iceberg/demo/v/comment", json={"comment": "hi"})
    assert r.json() == {"comment": "hi"}
    assert fake.calls[-1]["sql"] == 'COMMENT ON VIEW "iceberg"."demo"."v" IS \'hi\''
    await client.put(f"{BASE}/table/iceberg/demo/v/comment", json={"comment": ""})
    assert fake.calls[-1]["sql"].endswith("IS NULL")


@pytest.mark.parametrize(
    "action,params,expect",
    [
        ("optimize", {}, 'ALTER TABLE "i"."s"."t" EXECUTE optimize'),
        ("expire_snapshots", {}, "EXECUTE expire_snapshots(retention_threshold => '7d')"),
        ("remove_orphan_files", {"retention_threshold": "14d"}, "retention_threshold => '14d')"),
        ("drop_extended_stats", {}, "EXECUTE drop_extended_stats"),
        ("analyze", {}, 'ANALYZE "i"."s"."t"'),
    ],
)
async def test_maintenance(client, fake, action, params, expect):
    body = {"catalog": "i", "schema": "s", "table": "t", "action": action, "params": params}
    r = await client.post(f"{BASE}/maintenance", json=body)
    assert r.status_code == 200 and expect in r.json()["sql"] and r.json()["error"] is None


async def test_maintenance_error_verbatim(client, fake):
    fake.when(r"expire_snapshots", error="Retention specified (0.00s) is shorter than the minimum")
    body = {"catalog": "i", "schema": "s", "table": "t", "action": "expire_snapshots",
            "params": {"retention_threshold": "0d"}}
    j = (await client.post(f"{BASE}/maintenance", json=body)).json()
    assert "shorter than the minimum" in j["error"]["message"]


@pytest.mark.parametrize(
    "patch",
    [{"action": "drop"}, {"table": 't";drop'}, {"catalog": "a b"},
     {"action": "expire_snapshots", "params": {"retention_threshold": "7d') x"}}],
)
async def test_maintenance_rejects(client, patch):
    body = {"catalog": "i", "schema": "s", "table": "t", "action": "optimize", "params": {}, **patch}
    assert (await client.post(f"{BASE}/maintenance", json=body)).status_code == 400


async def test_ddl_requires_admin(client, fake):
    h = {"X-Console-User": "bob"}
    assert (await client.post(f"{BASE}/schemas", json={"catalog": "i", "schema": "s"}, headers=h)).status_code == 403
    assert (await client.delete(f"{BASE}/schemas/i/s", params={"confirm": "s"}, headers=h)).status_code == 403
    assert (await client.delete(f"{BASE}/table/i/s/t", params={"confirm": "t"}, headers=h)).status_code == 403
    rn = await client.post(f"{BASE}/table/i/s/t/rename", json={"new_name": "u", "confirm": "t"}, headers=h)
    assert rn.status_code == 403
    assert (await client.post(f"{BASE}/ctas", json={"catalog": "i", "schema": "s", "table": "t", "sql": "select 1"},
                              headers=h)).status_code == 403
    assert not fake.calls


async def test_confirm_required(client, fake):
    assert (await client.delete(f"{BASE}/schemas/i/s", params={"confirm": "x"}, headers=ROOT)).status_code == 400
    assert (await client.delete(f"{BASE}/schemas/i/s", headers=ROOT)).status_code == 400
    assert (await client.delete(f"{BASE}/table/i/s/t", params={"confirm": "x"}, headers=ROOT)).status_code == 400
    r = await client.post(f"{BASE}/table/i/s/t/rename", json={"new_name": "u", "confirm": "x"}, headers=ROOT)
    assert r.status_code == 400
    assert not fake.calls


async def test_ddl_flow(client, fake):
    fake.when(r"information_schema\.tables", ["t"], [["BASE TABLE"]])
    r = await client.post(f"{BASE}/schemas", json={"catalog": "iceberg", "schema": "scr"}, headers=ROOT)
    assert r.status_code == 200 and fake.calls[-1]["sql"] == 'CREATE SCHEMA "iceberg"."scr"'
    assert fake.calls[-1]["user"] == "root"
    r = await client.post(f"{BASE}/table/iceberg/scr/t/rename", json={"new_name": "u", "confirm": "t"}, headers=ROOT)
    assert fake.calls[-1]["sql"] == 'ALTER TABLE "iceberg"."scr"."t" RENAME TO "iceberg"."scr"."u"'
    await client.delete(f"{BASE}/table/iceberg/scr/u", params={"confirm": "u"}, headers=ROOT)
    assert fake.calls[-1]["sql"] == 'DROP TABLE "iceberg"."scr"."u"'
    await client.delete(f"{BASE}/schemas/iceberg/scr", params={"confirm": "scr"}, headers=ROOT)
    assert fake.calls[-1]["sql"] == 'DROP SCHEMA "iceberg"."scr"'


async def test_drop_view_and_nonempty_schema(client, fake):
    fake.when(r"information_schema\.tables", ["t"], [["VIEW"]])
    await client.delete(f"{BASE}/table/i/s/v", params={"confirm": "v"}, headers=ROOT)
    assert fake.calls[-1]["sql"] == 'DROP VIEW "i"."s"."v"'
    fake.when(r"DROP SCHEMA", error="Schema 's' is not empty")
    r = await client.delete(f"{BASE}/schemas/i/s", params={"confirm": "s"}, headers=ROOT)
    assert r.status_code == 409 and "not empty" in r.json()["detail"]


async def test_ctas_validation(client, fake):
    ok = {"catalog": "i", "schema": "s", "table": "n", "sql": "SELECT a FROM tpch.tiny.nation"}
    r = await client.post(f"{BASE}/ctas", json=ok, headers=ROOT)
    assert r.status_code == 200 and fake.calls[-1]["sql"].startswith('CREATE TABLE "i"."s"."n" AS SELECT')
    for bad in ("DROP TABLE x", "select 1; select 2", "insert into t values (1)", "select ("):
        r = await client.post(f"{BASE}/ctas", json={**ok, "sql": bad}, headers=ROOT)
        assert r.status_code == 400, bad
    r = await client.post(f"{BASE}/ctas", json={**ok, "table": "n;x"}, headers=ROOT)
    assert r.status_code == 400


# ------------------------------------------------------------------ schema browser (objects)


def _tables(fake, n=5):
    fake.when(r"information_schema\.tables", ["n", "t"], [[f"t{i}", "BASE TABLE"] for i in range(n)] + [["v", "VIEW"]])


async def test_tree_schema_paging(client, fake):
    _tables(fake, 5)
    p = (await client.get(f"{BASE}/tree", params={"catalog": "iceberg", "schema": "demo", "limit": 2, "offset": 2})).json()
    assert p["total"] == 6 and [t["name"] for t in p["tables"]] == ["t2", "t3"]
    q = (await client.get(f"{BASE}/tree", params={"catalog": "iceberg", "schema": "demo", "q": "V"})).json()
    assert q == {"tables": [{"name": "v", "type": "VIEW"}], "total": 1}
    assert len(fake.calls) == 1  # one cached listing


async def test_objects_without_db_degrades(client, fake):
    _tables(fake, 3)
    j = (await client.get(f"{BASE}/objects", params={"catalog": "iceberg", "schema": "demo"})).json()
    assert j["total"] == 4 and j["items"][0]["name"] == "t0" and j["items"][0]["owner"] is None
    assert j["sources"]["gov_tags_tags"] is False


async def test_objects_bad_sort_and_ident(client, fake):
    assert (await client.get(f"{BASE}/objects", params={"catalog": "a", "schema": "b", "sort": "zzz"})).status_code == 400
    assert (await client.get(f"{BASE}/objects", params={"catalog": 'a"', "schema": "b"})).status_code == 400


def test_enrich_filter_sort_paging():
    import asyncio
    from datetime import UTC, datetime, timedelta

    from console_api.features.catalog_explorer import objects as o
    from console_api.testing.db import FakeDb

    now = datetime.now(UTC)
    db = (
        FakeDb()
        .when(r"FROM gov_tags_contacts", [{"fqn": "iceberg.mart", "owner": "alice", "team": "fin"},
                                          {"fqn": "iceberg.mart.b", "owner": "bob", "team": None}])
        .when(r"FROM gov_tags_tags", [
            {"fqn": "iceberg", "key": "domain", "value": "finance"},
            {"fqn": "iceberg.mart", "key": "tier", "value": "gold"},
            {"fqn": "iceberg.mart.a", "key": "certified", "value": "true"},
            {"fqn": "iceberg.mart.a", "key": "contains_pii", "value": "true"},
            {"fqn": "iceberg.mart.b", "key": "certified", "value": "false"},
            {"fqn": "iceberg.mart.b", "key": "tier", "value": "bronze"},
        ])
        .when(r"FROM dataset_heat_daily WHERE left", [
            {"fqn": "iceberg.mart.a", "reads_7d": 90, "reads_30d": 300, "last_read_at": now, "last_write_at": now - timedelta(days=1)},
            {"fqn": "iceberg.mart.c", "reads_7d": 0, "reads_30d": 1, "last_read_at": now - timedelta(days=40), "last_write_at": None},
        ])
        .when(r"min\(day\)", [])
        .when(r"FROM health_score_latest", [{"fqn": "iceberg.mart.a", "score": 76.4, "flags": ["no_sla"]}])
    )
    db.fetchval = lambda sql, *a: _aw(now.date() - timedelta(days=100))  # type: ignore[method-assign]
    tables = [{"name": n, "type": "TABLE"} for n in ("a", "b", "c")] + [{"name": "vv", "type": "VIEW"}]
    rows, src = asyncio.run(o.enrich(db, "iceberg", "mart", tables))
    by = {r["name"]: r for r in rows}
    assert by["a"]["certified"] and by["a"]["pii"] and by["a"]["tier"] == "gold" and by["a"]["domain"] == "finance"
    assert by["a"]["owner"] == "alice" and by["b"]["owner"] == "bob" and by["b"]["team"] == "fin"
    assert not by["b"]["certified"] and by["b"]["tier"] == "bronze"
    assert by["a"]["heat"] == "hot" and by["c"]["heat"] == "cold" and by["b"]["heat"] == "dormant"
    assert by["a"]["health"] == 76 and by["a"]["health_flags"] == ["no_sla"] and by["a"]["last_updated"]
    assert src["gov_tags_tags"] and src["dataset_heat"]
    assert [r["name"] for r in o.filter_rows(rows, certified=True)] == ["a"]
    assert [r["name"] for r in o.filter_rows(rows, kind="view")] == ["vv"]
    assert [r["name"] for r in o.filter_rows(rows, q="ALICE")] == ["a", "c", "vv"]
    # nulls last in both directions
    assert [r["name"] for r in o.sort_rows(rows, "reads_30d", "desc")][:3] == ["a", "c", "b"]
    assert [r["name"] for r in o.sort_rows(rows, "reads_30d", "asc")][0] == "b"
    assert [r["name"] for r in o.sort_rows(rows, "last_updated", "desc")][-1] in ("b", "c", "vv")
    assert o.sort_rows(rows, "tier", "asc")[0]["name"] == "a"
    f = o.facets(rows)
    assert f["certified"] == 1 and f["pii"] == 1 and f["tiers"] == {"gold": 3, "bronze": 1}


async def _aw(v):
    return v
