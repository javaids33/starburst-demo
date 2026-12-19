from __future__ import annotations

from datetime import UTC, datetime

from console_api.features.usage_insights import worker
from console_api.testing import FakeDb, make_ctx

SQL = (
    "SELECT * FROM iceberg.m.orders o JOIN iceberg.m.customer c ON o.custkey = c.custkey "
    "WHERE o.status = 'F'"
)


def row(user="alice", sql=SQL, seq=1, state="FINISHED", source="superset"):
    return {
        "query_id": f"q{seq}", "user_name": user, "sql": sql, "state": state, "source": source,
        "catalog": "iceberg", "schema_name": "m", "completed_seq": seq, "end_time": datetime.now(UTC),
        "input_tables": ["iceberg.m.orders", "iceberg.m.customer", "system.runtime.nodes"], "tables": [],
    }


def test_canon_drops_system_and_information_schema():
    assert worker.canon("System.runtime.queries") is None
    assert worker.canon("iceberg.information_schema.tables") is None
    assert worker.canon("Iceberg.M.Orders$snapshots") == "iceberg.m.orders"
    assert worker.canon("orders") is None


def test_aggregate_counts_each_kind_per_user_and_input_set():
    agg = worker.aggregate([row("alice", seq=1), row("alice", seq=2), row("bob", seq=3)])
    kinds = {k[0] for k in agg}
    assert kinds == {"tool", "shape", "join", "filter", "column"}
    join = {k: v for k, v in agg.items() if k[0] == "join" and k[1] == "iceberg.m.orders"}
    (k, v), = [(k, v) for k, v in join.items() if k[4] == "alice"]
    assert k[2] == "iceberg.m.customer" and k[3] == "custkey = custkey" and v[0] == 2
    # every fact carries the full (system-free) input set, used for RBAC
    assert all(k[6] == ("iceberg.m.customer", "iceberg.m.orders") for k in agg)
    tool = [k for k in agg if k[0] == "tool"]
    assert {k[3] for k in tool} == {"superset"}


def test_aggregate_skips_failed_queries_and_keeps_raw_only_on_shapes():
    agg = worker.aggregate([row(state="FAILED")])
    assert agg == {}
    agg = worker.aggregate([row()])
    assert all(v[3] is None for k, v in agg.items() if k[0] != "shape")
    assert any(v[3] and "'F'" in v[3] for k, v in agg.items() if k[0] == "shape")
    assert all("'F'" not in (v[2] or "") for v in agg.values())  # the stored example is masked


def test_unparseable_sql_still_records_tool_usage():
    agg = worker.aggregate([row(sql="select from where ((")])
    assert {k[0] for k in agg} == {"tool"}


async def test_ingest_writes_facts_and_advances_the_watermark_in_one_transaction():
    db = FakeDb()
    db.when(r"core_watermarks WHERE consumer", [{"value": 0}])
    db.when(r"FROM query_events_completed", [row("alice", seq=5), row("bob", seq=6)])
    ctx = make_ctx(db=db)
    n = await worker.ingest_once(ctx)
    assert n == 2
    assert db.calls(r"INSERT INTO usage_insights_facts")
    marks = [a for s, a in db.calls(r"INSERT INTO core_watermarks")]
    assert any(a[0] == "usage_insights" and a[1] == 6 for a in marks)


async def test_ingest_with_no_rows_writes_nothing():
    db = FakeDb()
    ctx = make_ctx(db=db)
    assert await worker.ingest_once(ctx) == 0
    assert not db.calls(r"INSERT INTO usage_insights_facts")


def test_a_view_named_in_sql_gets_tool_facts_like_its_physical_inputs():
    """Views never appear in input_tables; without tool facts their summary and 'tables I read' stay empty."""
    r = row(sql="SELECT status, count(*) FROM iceberg.m.orders_v GROUP BY status")
    r["input_tables"] = ["iceberg.m.orders"]
    tools = {k[1] for k in worker.aggregate([r]) if k[0] == "tool"}
    assert tools == {"iceberg.m.orders", "iceberg.m.orders_v"}
