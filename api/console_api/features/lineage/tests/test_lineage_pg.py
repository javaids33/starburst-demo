"""Ingest, graph and router tests on a real Postgres schema (skipped without CONSOLE_TEST_DATABASE_URL)."""

from __future__ import annotations

import itertools
import random
from datetime import UTC, datetime, timedelta

import pytest
from psycopg.types.json import Jsonb

from console_api.core.event_mapping import map_event
from console_api.features.lineage import graph as g
from console_api.features.lineage import ingest, views
from console_api.features.lineage.service import LineageService
from console_api.testing.db import make_ctx
from console_api.testing.events import load_fixture, make_trino_event

pytestmark = pytest.mark.pg_features("lineage")

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def row_from(body: dict) -> dict:
    row = dict(map_event(body).row)
    row.setdefault("query_id", body["metadata"]["queryId"])
    return row


def ctas(qid: str, src: str, dst: str, cols: list[tuple[str, list[tuple[str, str]]]], at: datetime = T0) -> dict:
    return row_from(make_trino_event(
        "completed", qid, sql=f"CREATE TABLE {dst} AS SELECT * FROM {src}", query_type="DATA_DEFINITION",
        inputs=[(src, [c for c, _ in cols], 1)], output=(dst, cols), end_time=at))


async def test_completed_insert_fixture(pg_db):
    row = row_from(load_fixture("completed_insert"))
    assert row["output_table"] and row["input_tables"]
    await ingest.apply_row(pg_db, row)
    edges = await pg_db.fetch("SELECT * FROM lineage_edges")
    assert len(edges) == 1
    e = edges[0]
    assert (e["src"], e["dst"], e["edge_type"], e["run_count"]) == (
        row["input_tables"][0], row["output_table"], "write", 1)
    cols = await pg_db.fetch("SELECT * FROM lineage_column_edges ORDER BY dst_col")
    assert [(c["src_col"], c["dst_col"], c["transform"]) for c in cols] == [
        ("id", "id", "passthrough"), ("name", "name", "passthrough")]
    n = await pg_db.fetchrow("SELECT * FROM lineage_nodes WHERE id = %s", row["output_table"])
    assert n["last_write_query_id"] == row["query_id"] and n["last_write_at"] is not None


async def test_ctas_edge_and_column_edges(pg_db):
    t = "iceberg.demo.t"
    r = ctas("q1", t, "iceberg.scratch_lineage.x", [("id", [(t, "id")]), ("tot", [(t, "a"), (t, "b")])])
    await ingest.apply_row(pg_db, r)
    assert await pg_db.fetchval("SELECT count(*) FROM lineage_edges WHERE src='iceberg.demo.t' "
                                "AND dst='iceberg.scratch_lineage.x'") == 1
    rows = await pg_db.fetch("SELECT * FROM lineage_column_edges")
    cols = {(c["src_col"], c["dst_col"]): c["transform"] for c in rows}
    assert cols == {("id", "id"): "passthrough", ("a", "tot"): "derived", ("b", "tot"): "derived"}


async def test_replay_any_order_never_double_counts(pg_db):
    rows = [ctas(f"q{i}", "a.s.t", "a.s.u", [("id", [("a.s.t", "id")])], T0 + timedelta(minutes=i)) for i in range(4)]
    seq = list(itertools.chain(rows, rows[::-1], rows))
    random.Random(1).shuffle(seq)
    for r in seq:
        await ingest.apply_row(pg_db, r)
    e = await pg_db.fetchrow("SELECT * FROM lineage_edges")
    assert e["run_count"] == 4
    assert e["last_query_id"] == "q3"
    assert e["last_seen"] == T0 + timedelta(minutes=3)
    assert e["first_seen"] == T0
    assert await pg_db.fetchval("SELECT count(*) FROM lineage_edge_runs") == 4
    n = await pg_db.fetchrow("SELECT * FROM lineage_nodes WHERE id='a.s.u'")
    assert n["last_write_query_id"] == "q3"


async def test_select_only_touches_existing_nodes(pg_db):
    r = row_from(make_trino_event("completed", "qs", inputs=[("a.s.t", ["id"], 1)], end_time=T0))
    await ingest.apply_row(pg_db, r)
    assert await pg_db.fetchval("SELECT count(*) FROM lineage_nodes") == 0
    await ingest.apply_row(pg_db, ctas("q1", "a.s.t", "a.s.u", [("id", [("a.s.t", "id")])], T0))
    later = row_from(make_trino_event(
        "completed", "qs2", inputs=[("a.s.t", ["id"], 1)], end_time=T0 + timedelta(hours=1)))
    await ingest.apply_row(pg_db, later)
    n = await pg_db.fetchrow("SELECT * FROM lineage_nodes WHERE id='a.s.t'")
    assert n["last_seen"] == T0 + timedelta(hours=1)
    assert await pg_db.fetchval("SELECT count(*) FROM lineage_edges") == 1


async def test_failed_query_ignored(pg_db):
    r = ctas("qf", "a.s.t", "a.s.u", [("id", [("a.s.t", "id")])])
    r["state"] = "FAILED"
    await ingest.apply_row(pg_db, r)
    assert await pg_db.fetchval("SELECT count(*) FROM lineage_edges") == 0


async def seed_chain(db):
    now = T0
    for q, (s, d) in enumerate([("stg.s.orders", "marts.s.daily"), ("marts.s.daily", "kpi.s.revenue"),
                                ("stg.s.items", "marts.s.daily")]):
        await ingest.apply_row(db, ctas(f"c{q}", s, d, [("id", [(s, "id")])], now))


async def test_seeded_graph_and_depth(pg_db):
    await seed_chain(pg_db)
    svc = LineageService(make_ctx(db=pg_db))
    down = await svc.downstream("stg.s.orders", 5)
    assert [(d["fqn"], d["distance"]) for d in down] == [("marts.s.daily", 1), ("kpi.s.revenue", 2)]
    assert down[1]["path"] == ["stg.s.orders", "marts.s.daily", "kpi.s.revenue"]
    d1 = await svc.downstream("stg.s.orders", 1)
    assert [d["fqn"] for d in d1] == ["marts.s.daily"]
    up = await svc.upstream("kpi.s.revenue", 5)
    assert {u["fqn"] for u in up} == {"marts.s.daily", "stg.s.orders", "stg.s.items"}
    gr = await svc.graph("marts.s.daily", "both", 3)
    assert {n["id"] for n in gr["nodes"]} == {"stg.s.orders", "stg.s.items", "marts.s.daily", "kpi.s.revenue"}
    assert len(gr["edges"]) == 3 and gr["truncated"] is False
    g1 = await svc.graph("marts.s.daily", "down", 1)
    assert [n["id"] for n in g1["nodes"]] == ["marts.s.daily", "kpi.s.revenue"]
    cu = await svc.column_upstream("kpi.s.revenue.id")
    assert [c["fqn"] for c in cu] == ["marts.s.daily.id", "stg.s.items.id", "stg.s.orders.id"] or \
        {c["fqn"] for c in cu} == {"marts.s.daily.id", "stg.s.items.id", "stg.s.orders.id"}
    cd = await svc.column_downstream("stg.s.orders.id")
    assert [c["fqn"] for c in cd] == ["marts.s.daily.id", "kpi.s.revenue.id"]


async def test_cycles_terminate(pg_db):
    for q, (s, d) in enumerate([("a.s.x", "a.s.y"), ("a.s.y", "a.s.z"), ("a.s.z", "a.s.x")]):
        await ingest.apply_row(pg_db, ctas(f"cy{q}", s, d, [("id", [(s, "id")])]))
    svc = LineageService(make_ctx(db=pg_db))
    down = await svc.downstream("a.s.x", 10)
    assert {d["fqn"] for d in down} == {"a.s.y", "a.s.z"}
    gr = await g.graph(pg_db, "a.s.x", "both", 10)
    assert len(gr["edges"]) == 3
    assert [c["fqn"] for c in await svc.column_downstream("a.s.x.id", 10)] == ["a.s.y.id", "a.s.z.id"]


async def test_view_chain_t_v1_v2(pg_db):
    now = T0
    await views.apply_view(pg_db, "iceberg", {"schema": "demo", "name": "v1", "columns": ["id"],
                                              "sql": "SELECT id FROM t"}, now)
    await views.apply_view(pg_db, "iceberg", {"schema": "demo", "name": "v2", "columns": ["id"],
                                              "sql": "SELECT id FROM iceberg.demo.v1"}, now)
    svc = LineageService(make_ctx(db=pg_db))
    down = await svc.downstream("iceberg.demo.t", 5)
    assert [(d["fqn"], d["kind"]) for d in down] == [("iceberg.demo.v1", "view"), ("iceberg.demo.v2", "view")]
    kinds = await g.node_kinds(pg_db, ["iceberg.demo.t", "iceberg.demo.v1"])
    assert kinds == {"iceberg.demo.t": "table", "iceberg.demo.v1": "view"}
    assert [c["fqn"] for c in await svc.column_downstream("iceberg.demo.t.id")] == [
        "iceberg.demo.v1.id", "iceberg.demo.v2.id"]
    # re-scan with changed definition: old source edge goes stale, rescan twice keeps run_count stable
    await views.apply_view(pg_db, "iceberg", {"schema": "demo", "name": "v1", "columns": ["id"],
                                              "sql": "SELECT id FROM u"}, now)
    await views.apply_view(pg_db, "iceberg", {"schema": "demo", "name": "v1", "columns": ["id"],
                                              "sql": "SELECT id FROM u"}, now)
    e = {(r["src"], r["stale"]) for r in await pg_db.fetch("SELECT * FROM lineage_edges WHERE dst='iceberg.demo.v1'")}
    assert e == {("iceberg.demo.t", True), ("iceberg.demo.u", False)}


async def test_view_parse_error_recorded(pg_db):
    r = await views.apply_view(pg_db, "iceberg", {"schema": "demo", "name": "bad", "columns": [],
                                                  "sql": "SELEKT ((("}, T0)
    assert r["ok"] is False
    assert await pg_db.fetchval("SELECT count(*) FROM lineage_view_errors WHERE fqn='iceberg.demo.bad'") == 1


async def test_stale_after_30_days(pg_db):
    await ingest.apply_row(pg_db, ctas("old", "a.s.t", "a.s.u", [("id", [("a.s.t", "id")])],
                                       datetime.now(UTC) - timedelta(days=31)))
    await ingest.apply_row(pg_db, ctas("new", "a.s.p", "a.s.q", [("id", [("a.s.p", "id")])], datetime.now(UTC)))
    assert await views.mark_stale(pg_db) == 1
    assert await pg_db.fetchval("SELECT stale FROM lineage_edges WHERE src='a.s.t'") is True


async def test_watermark_consumer_excludes_internal(pg_db):
    from console_api.core import watermark

    ctx = make_ctx(db=pg_db)
    for qid, src, internal in [("w1", "console-test", False), ("w2", "console-internal", True)]:
        body = make_trino_event("completed", qid, sql="INSERT INTO a.s.u SELECT * FROM a.s.t",
                                query_type="INSERT", source=src, inputs=[("a.s.t", ["id"], 1)],
                                output=("a.s.u", [("id", [("a.s.t", "id")])]))
        r = map_event(body, ctx.settings).row
        r = {**r, "query_id": qid}
        await pg_db.execute(
            "INSERT INTO query_events (query_id, state, internal, input_tables, output_table, column_lineage, "
            "end_time, completed_seq) VALUES (%s, 'FINISHED', %s, %s, %s, %s, now(), "
            "nextval('query_events_completed_seq'))",
            qid, internal, r["input_tables"], r["output_table"], Jsonb(r["column_lineage"]))
    assert await ingest.drain(ctx) == 1
    assert await pg_db.fetchval("SELECT run_count FROM lineage_edges") == 1
    assert await watermark.get(ctx, "lineage") > 0
    assert await ingest.drain(ctx) == 0


async def test_router(pg_db):
    from console_api.testing.db import app_client

    await seed_chain(pg_db)
    async with app_client(["lineage"], db=pg_db, user="alice", admins="admin") as c:
        r = await c.get("/api/v1/lineage/graph", params={"root": "marts.s.daily", "direction": "down", "depth": 1})
        assert r.status_code == 200, r.text
        body = r.json()
        assert [n["id"] for n in body["nodes"]] == ["marts.s.daily", "kpi.s.revenue"]
        assert body["edges"][0]["run_count"] == 1 and body["truncated"] is False
        r = await c.get("/api/v1/lineage/graph", params={"root": "marts.s.daily", "columns": "true"})
        assert r.json()["column_edges"]
        assert (await c.get("/api/v1/lineage/node/marts.s.daily")).json()["downstream"][0]["fqn"] == "kpi.s.revenue"
        assert (await c.get("/api/v1/lineage/node/nope.s.t")).status_code == 404
        cols = (await c.get("/api/v1/lineage/columns", params={"fqn": "marts.s.daily"})).json()
        assert {x["src_table"] for x in cols["upstream"]} == {"stg.s.orders", "stg.s.items"}
        assert (await c.get("/api/v1/lineage/columns", params={"fqn": "kpi.s.revenue.id"})).json()["upstream"]
        lst = (await c.get("/api/v1/lineage")).json()
        assert lst["total"] == 4
        assert (await c.post("/api/v1/lineage/edges", json={"src": "x.s.a", "dst": "x.s.b"})).status_code == 200
        assert (await c.post("/api/v1/lineage/edges", json={"src": "x.s.a", "dst": "x.s.b"})).status_code == 200
        g2 = (await c.get("/api/v1/lineage/graph", params={"root": "x.s.a"})).json()
        assert g2["edges"][0]["edge_type"] == "manual" and g2["edges"][0]["run_count"] == 1
        assert (await c.delete("/api/v1/lineage/edges", params={"src": "x.s.a", "dst": "x.s.b"})).status_code == 403
        assert (await c.post("/api/v1/lineage/rescan")).status_code == 403
        c.headers["X-Console-User"] = "admin"
        assert (await c.delete("/api/v1/lineage/edges", params={"src": "x.s.a", "dst": "x.s.b"})).status_code == 200
        assert (await c.delete("/api/v1/lineage/edges", params={"src": "x.s.a", "dst": "x.s.b"})).status_code == 404
        assert (await c.get("/api/v1/lineage/")).status_code == 200
        assert c.ctx.registry.get("service", "lineage") is not None


async def test_mv_over_mv_keeps_logical_view_edges(pg_db):
    """Managed MVs: CTAS b__v1 reads view a (Trino reports only a__v1 as input; `tables` also names a), then
    CREATE VIEW b AS SELECT * FROM b__v1 reads nothing. Both must leave edges so a's failure reaches b."""
    a, a1, b, b1 = "iceberg.m.a", "iceberg.m.a__v1", "iceberg.m.b", "iceberg.m.b__v1"
    await ingest.apply_row(pg_db, row_from(make_trino_event(
        "completed", "mv1", sql=f"CREATE TABLE {b1} AS SELECT * FROM {a}", query_type="INSERT",
        inputs=[(a1, ["id"], 1)], output=(b1, [("id", [(a1, "id")])]), tables=[a1, a], end_time=T0)))
    await ingest.apply_row(pg_db, row_from(make_trino_event(
        "completed", "mv2", sql=f"CREATE OR REPLACE VIEW {b} AS SELECT * FROM {b1}", query_type="DATA_DEFINITION",
        output=(b, []), tables=[b1], end_time=T0)))
    edges = {(r["src"], r["dst"], r["edge_type"]) for r in await pg_db.fetch("SELECT * FROM lineage_edges")}
    assert edges == {(a1, b1, "write"), (a, b1, "write"), (b1, b, "view")}
    down = await LineageService(make_ctx(db=pg_db)).downstream(a, 5)
    assert [(d["fqn"], d["distance"]) for d in down] == [(b1, 1), (b, 2)]


async def test_view_over_view_skips_transitive_base_edge(pg_db):
    """CREATE VIEW top AS SELECT * FROM mid reports both mid and its base src; only mid is a direct source."""
    src, mid, top = "iceberg.v.src", "iceberg.v.mid", "iceberg.v.top"
    await ingest.apply_row(pg_db, row_from(make_trino_event(
        "completed", "v1", sql=f"CREATE VIEW {mid} AS SELECT * FROM {src}", query_type="DATA_DEFINITION",
        output=(mid, []), tables=[src], end_time=T0)))
    await ingest.apply_row(pg_db, row_from(make_trino_event(
        "completed", "v2", sql=f"CREATE VIEW {top} AS SELECT * FROM {mid}", query_type="DATA_DEFINITION",
        output=(top, []), tables=[mid, src], end_time=T0)))
    edges = {(r["src"], r["dst"]) for r in await pg_db.fetch("SELECT * FROM lineage_edges")}
    assert edges == {(src, mid), (mid, top)}
