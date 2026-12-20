from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from console_api.core import watermark
from console_api.features.usage import ingest
from console_api.features.usage.contract import GOLDEN
from console_api.testing import app_client, make_ctx

pytestmark = pytest.mark.pg_features("usage")

ORDERS = "iceberg.sales.orders"


async def add_event(db, qid, user, tables, *, cols=None, ago_days=0.0, state="FINISHED", tags=(), bytes_=100):
    seq = await db.fetchval("SELECT nextval('query_events_completed_seq')")
    io = [{"fqn": t, "columns": (cols or {}).get(t, [])} for t in tables]
    from console_api.core.db import Jsonb

    await db.execute(
        "INSERT INTO query_events (query_id, internal, state, user_name, tables, input_tables, io_inputs, "
        "client_tags, end_time, physical_input_bytes, physical_input_rows, completed_seq) "
        "VALUES (%s, false, %s, %s, %s, %s, %s, %s, %s, %s, 10, %s)",
        qid, state, user, list(tables), list(tables), Jsonb(io), list(tags),
        datetime.now(UTC) - timedelta(days=ago_days), bytes_, seq,
    )


async def run_ingest(db):
    ctx = make_ctx(db=db)
    while await ingest.ingest_once(ctx, limit=2):
        pass
    return ctx


def test_extract_excludes_system_and_suffix():
    row = {"input_tables": ["System.runtime.queries", "iceberg.sales.orders$snapshots", "x.information_schema.t",
                             "iceberg.sales.orders", "jmx.current.t"]}
    assert ingest.extract_tables(row) == [ORDERS]
    assert ingest.extract_tables({"input_tables": [], "tables": ["a.b.c"]}) == ["a.b.c"]


def test_extract_columns():
    row = {"io_inputs": [{"fqn": ORDERS, "columns": ["ID", {"name": "amt"}]}]}
    assert ingest.extract_columns(row) == {ORDERS: {"id", "amt"}}


async def test_ingest_counts_users_and_idempotent(pg_db):
    await add_event(pg_db, "q1", "alice", [ORDERS], cols={ORDERS: ["id", "amt"]})
    await add_event(pg_db, "q2", "alice", [ORDERS], cols={ORDERS: ["id"]})
    await add_event(pg_db, "q3", "bob", [ORDERS, "system.runtime.nodes"], cols={ORDERS: ["id"]})
    await add_event(pg_db, "q4", "bob", ["system.runtime.nodes"])
    await add_event(pg_db, "q5", "carol", [ORDERS], tags=["feature:quality_checks"])
    await run_ingest(pg_db)
    async with app_client(["usage"], db=pg_db) as c:
        top = (await c.get("/api/v1/usage/tables/top")).json()
        assert [(i["fqn"], i["queries"], i["distinct_users"]) for i in top["items"]] == [(ORDERS, 3, 2)]
        cols = (await c.get("/api/v1/usage/columns", params={"table": ORDERS})).json()["items"]
        assert {(i["column_name"], i["queries"]) for i in cols} == {("id", 3), ("amt", 1)}
        # replay from zero: counts unchanged
        await watermark.reset(make_ctx(db=pg_db), "usage", 0)
        await run_ingest(pg_db)
        top2 = (await c.get("/api/v1/usage/tables/top")).json()
        assert top2["items"][0]["queries"] == 3
        v = await pg_db.fetchrow("SELECT * FROM usage_table_30d WHERE fqn = %s", ORDERS)
        assert (v["queries"], v["distinct_users"], v["score"]) == (3, 2, 9)
        pop = (await c.get("/api/v1/usage/popularity", params={"fqns": f"{ORDERS},iceberg.x.y"})).json()
        assert pop["items"][1] == {"fqn": "iceberg.x.y", "reads_30d": 0, "users_30d": 0}
        assert pop["items"][0]["reads_30d"] == 3


async def test_trending_and_unused(pg_db):
    # previous window: 2 queries; current window: 4 (doubled)
    for i in range(2):
        await add_event(pg_db, f"p{i}", "alice", [ORDERS], ago_days=9)
    for i in range(4):
        await add_event(pg_db, f"c{i}", "alice", [ORDERS], ago_days=1)
    await add_event(pg_db, "old", "bob", ["iceberg.sales.legacy"], ago_days=60)
    await run_ingest(pg_db)
    async with app_client(["usage"], db=pg_db) as c:
        tr = (await c.get("/api/v1/usage/trending", params={"window": 7})).json()["items"]
        row = next(i for i in tr if i["fqn"] == ORDERS)
        assert row["current"] == 4 and row["previous"] == 2 and row["trend_pct"] == 100.0 and len(row["spark"]) == 14
        un = (await c.get("/api/v1/usage/unused", params={"days": 30})).json()["items"]
        assert [i["fqn"] for i in un] == ["iceberg.sales.legacy"]
        assert un[0]["days_unused"] >= 59


async def test_product_usage_dedups(pg_db):
    t2 = "iceberg.sales.customers"
    await add_event(pg_db, "q1", "alice", [ORDERS, t2])  # touches both members: one query
    await add_event(pg_db, "q2", "bob", [t2])
    await run_ingest(pg_db)
    async with app_client(["usage"], db=pg_db, user="root", admins="root") as c:
        r = await c.post("/api/v1/usage/products", json={"name": "Sales", "members": [ORDERS, t2, ORDERS.upper()]})
        assert r.status_code == 201 and r.json()["members"] == [t2, ORDERS]
        pid = r.json()["id"]
        assert (await c.post("/api/v1/usage/products", json={"name": "Sales"})).status_code == 409
        u = (await c.get(f"/api/v1/usage/products/{pid}/usage")).json()
        assert u["queries"] == 2 and u["users"] == 2
        r = await c.put(f"/api/v1/usage/products/{pid}", json={"name": "Sales2", "members": [t2]})
        assert r.json()["name"] == "Sales2" and r.json()["members"] == [t2]
        assert (await c.get("/api/v1/usage/products")).json()["items"][0]["member_count"] == 1
        assert (await c.delete(f"/api/v1/usage/products/{pid}")).status_code == 200
        assert (await c.get(f"/api/v1/usage/products/{pid}")).status_code == 404


async def test_delete_product_requires_admin(pg_db):
    async with app_client(["usage"], db=pg_db, user="mallory") as c:
        pid = (await c.post("/api/v1/usage/products", json={"name": "P"})).json()["id"]
        assert (await c.delete(f"/api/v1/usage/products/{pid}")).status_code == 403


async def test_table_usage_without_workload_view(pg_db):
    await add_event(pg_db, "q1", "alice", [ORDERS])
    await run_ingest(pg_db)
    async with app_client(["usage"], db=pg_db) as c:
        r = (await c.get(f"/api/v1/usage/tables/{ORDERS}/usage")).json()
        assert r["totals"]["queries"] == 1 and r["top_users"][0]["user_name"] == "alice" and r["workload_types"] == []


async def test_golden_contract(pg_db):
    from datetime import date

    for ago, f, u, q, b, r, fl in GOLDEN["table_daily"]:
        await pg_db.execute(
            "INSERT INTO usage_table_daily VALUES (%s,%s,%s,%s,%s,%s,%s)",
            date.today() - timedelta(days=ago), f, u, q, b, r, fl,
        )
    for fqn, exp in GOLDEN["usage_table_30d"].items():
        v = await pg_db.fetchrow("SELECT * FROM usage_table_30d WHERE fqn = %s", fqn)
        assert {k: v[k] for k in exp} == exp
    async with app_client(["usage"], db=pg_db) as c:
        r = await c.get("/api/v1/usage/popularity", params={"fqns": "iceberg.sales.orders,iceberg.sales.nope"})
        assert r.json() == GOLDEN["popularity_response"]


def test_logical_strips_only_registered_mv_versions():
    mvs = frozenset({"iceberg.acme.exec_kpi"})
    assert ingest.logical("iceberg.acme.exec_kpi__v4", mvs) == "iceberg.acme.exec_kpi"
    assert ingest.logical("iceberg.acme.other__v4", mvs) == "iceberg.acme.other__v4"
    assert ingest.extract_tables({"input_tables": ["iceberg.acme.exec_kpi__v1", "iceberg.acme.exec_kpi"]}, mvs) == [
        "iceberg.acme.exec_kpi"
    ]


async def test_mv_versions_fold_into_logical_table(pg_db):
    kpi = "iceberg.acme.exec_kpi"
    await pg_db.execute(
        "CREATE TABLE managed_mv_defs (catalog text, schema_name text, name text)"
    )
    await pg_db.execute("INSERT INTO managed_mv_defs VALUES ('iceberg', 'acme', 'exec_kpi')")
    await add_event(pg_db, "m1", "alice", [kpi + "__v1"])
    await add_event(pg_db, "m2", "bob", [kpi + "__v2"])
    await run_ingest(pg_db)
    # legacy rows recorded under a physical version are folded on read
    await pg_db.execute(
        "INSERT INTO usage_table_daily (day, fqn, user_name, queries) VALUES (current_date, %s, 'alice', 2)",
        kpi + "__v3",
    )
    async with app_client(["usage"], db=pg_db) as c:
        top = (await c.get("/api/v1/usage/tables/top")).json()["items"]
        assert [(i["fqn"], i["queries"], i["distinct_users"]) for i in top] == [(kpi, 4, 2)]


def test_normalize_tool():
    from console_api.features.usage.tools import normalize_tool as n

    assert n("Superset 2.1") == "superset"
    assert n("trino-python-client/0.330", None, None) == "python"
    assert n(None, "dbt-trino", None) == "dbt"
    assert n("prod_app") == "prod_app"
    assert n("MyTool 3.4.1") == "mytool"
    assert n(None, None, None) == "unknown"


async def test_by_source_tool_and_group_by(pg_db):
    for i, (src, user) in enumerate([("Superset 2.1", "alice"), ("Superset 3.0", "bob"), ("dbt-trino", "alice")]):
        await add_event(pg_db, f"s{i}", user, [ORDERS], ago_days=1)
        await pg_db.execute("UPDATE query_events SET source = %s WHERE query_id = %s", src, f"s{i}")
    await run_ingest(pg_db)
    async with app_client(["usage"], db=pg_db) as c:
        u = (await c.get(f"/api/v1/usage/tables/{ORDERS}/usage")).json()
        tools = {t["tool"]: t for t in u["by_tool"]}
        assert tools["superset"]["queries"] == 2 and tools["superset"]["users"] == 2
        assert tools["dbt"]["queries"] == 1
        assert {s["source"] for s in u["by_source"]} == {"Superset 2.1", "Superset 3.0", "dbt-trino"}
        assert u["by_team"][0]["team"] == "Unassigned"
        g = (await c.get("/api/v1/usage/tables/top", params={"group_by": "tool"})).json()
        assert g["items"][0]["group"] == "superset" and g["items"][0]["queries"] == 2
        t = (await c.get("/api/v1/usage/tables/top", params={"group_by": "team"})).json()
        assert t["items"][0]["group"] == "Unassigned" and t["items"][0]["users"] == 2


async def test_unused_orders_by_idle_age_and_filters(pg_db):
    await add_event(pg_db, "o1", "a", ["iceberg.sales.old"], ago_days=170)
    await add_event(pg_db, "o2", "a", ["iceberg.sales.mid"], ago_days=60)
    await add_event(pg_db, "o3", "a", ["iceberg.fin.mid2"], ago_days=60)
    await run_ingest(pg_db)
    async with app_client(["usage"], db=pg_db) as c:
        un = (await c.get("/api/v1/usage/unused", params={"days": 30})).json()["items"]
        assert [i["fqn"] for i in un][0] == "iceberg.sales.old"
        sch = (await c.get("/api/v1/usage/unused", params={"days": 30, "schema": "fin"})).json()["items"]
        assert [i["fqn"] for i in sch] == ["iceberg.fin.mid2"]
        young = (await c.get("/api/v1/usage/unused", params={"days": 30, "min_age_days": 100})).json()["items"]
        assert [i["fqn"] for i in young] == ["iceberg.sales.old"]


async def test_popularity_default_lists_top(pg_db):
    await add_event(pg_db, "p1", "a", [ORDERS], ago_days=1)
    await run_ingest(pg_db)
    async with app_client(["usage"], db=pg_db) as c:
        assert (await c.get("/api/v1/usage/popularity")).json()["items"][0]["fqn"] == ORDERS


def test_canon_drops_system_metadata_and_console_internal_objects():
    for bad in ("iceberg.system.iceberg_tables", "hive.system.t", "iceberg.console_meta.workflow_runs",
                "iceberg.information_schema.tables", "jmx.current.t", "system.runtime.queries"):
        assert ingest.canon(bad) is None
    assert ingest.canon("iceberg.sales.orders$snapshots") == ORDERS
    assert ingest.canon(ORDERS) == ORDERS


async def test_unused_never_lists_system_objects_even_when_stored(pg_db):
    await add_event(pg_db, "s1", "a", [ORDERS], ago_days=60)
    await run_ingest(pg_db)
    for f in ("iceberg.system.iceberg_tables", "iceberg.console_meta.workflow_runs"):
        await pg_db.execute(
            "INSERT INTO usage_table_daily (fqn, day, user_name, queries) VALUES (%s, current_date - 90, 'a', 1)", f)
    async with app_client(["usage"], db=pg_db) as c:
        un = (await c.get("/api/v1/usage/unused", params={"days": 30})).json()["items"]
        assert [i["fqn"] for i in un] == [ORDERS]
    await ingest.purge_system(make_ctx(db=pg_db))
    assert await pg_db.fetchval("SELECT count(*) FROM usage_table_daily WHERE fqn LIKE '%.system.%'") == 0
