from __future__ import annotations

from starkey_api.features.gov_sensitive_reads.ingest import Sensitive, classify_tool, process_rows, sensitive_hits
from starkey_api.testing import FakeDb, app_client, make_ctx

RULES = [
    {"id": 1, "field": "source", "pattern": "trino-cli", "tool_name": "trino-cli"},
    {"id": 2, "field": "user_agent", "pattern": "trino-python-client", "tool_name": "python-client"},
    {"id": 3, "field": "client_tag", "pattern": "dbt", "tool_name": "dbt"},
]
SENS = Sensitive([
    {"fqn": "iceberg.demo.people.ssn", "column_name": "ssn", "sensitivity": "pii"},
    {"fqn": "iceberg.demo.secret", "column_name": "*", "sensitivity": "restricted"},
])


def test_classify_tool():
    assert classify_tool(RULES, "trino-cli", None, []) == "trino-cli"
    assert classify_tool(RULES, None, "trino-python-client/0.3", []) == "python-client"
    assert classify_tool(RULES, None, None, ["DBT_run"]) == "dbt"
    assert classify_tool(RULES, "x", "y", ["z"]) == "other"


async def test_hits_direct_table_level_and_untagged():
    row = {"io_inputs": [
        {"fqn": "iceberg.demo.people", "columns": ["id", "SSN"], "physicalInputRows": 10},
        {"fqn": "iceberg.demo.secret", "columns": ["a", "b"], "physicalInputRows": 4},
        {"fqn": "iceberg.demo.plain", "columns": ["x"]},
    ]}
    hits = await sensitive_hits(row, SENS, None, {})
    assert sorted(hits) == [
        ("iceberg.demo.people", "ssn", "pii", 10, False),
        ("iceberg.demo.secret", "a", "restricted", 4, False),
        ("iceberg.demo.secret", "b", "restricted", 4, False),
    ]


async def test_rows_approx_for_single_input_and_view_resolution():
    class Lineage:
        async def column_upstream(self, f):
            return [{"fqn": "iceberg.demo.people.ssn"}] if f == "iceberg.demo.v.ssn_v" else []

    row = {"physical_input_rows": 7, "io_inputs": [{"fqn": "iceberg.demo.v", "columns": ["ssn_v", "other"]}]}
    hits = await sensitive_hits(row, SENS, Lineage(), {})
    assert hits == [("iceberg.demo.people", "ssn", "pii", 7, True)]
    two = {"physical_input_rows": 7, "io_inputs": [
        {"fqn": "iceberg.demo.people", "columns": ["ssn"]}, {"fqn": "iceberg.demo.plain", "columns": ["x"]}]}
    assert (await sensitive_hits(two, SENS, None, {}))[0][3:] == (None, False)


async def test_process_rows_filters_states_and_untagged():
    db = FakeDb().when("gov_tags_sensitive_columns", [
        {"fqn": "iceberg.demo.people.ssn", "column_name": "ssn", "sensitivity": "pii"}]).when(
        "FROM gov_sensitive_reads_client_rules", RULES).when("INSERT INTO gov_sensitive_reads_reads", rowcount=1)
    ctx = make_ctx(db=db)
    base = {"user_name": "alice", "source": "trino-cli", "client_tags": [], "io_inputs": [
        {"fqn": "iceberg.demo.people", "columns": ["ssn"]}]}
    rows = [
        {**base, "query_id": "q1", "state": "FINISHED"},
        {**base, "query_id": "q2", "state": "FAILED"},
        {"query_id": "q3", "state": "FINISHED", "io_inputs": [{"fqn": "iceberg.demo.plain", "columns": ["x"]}]},
    ]
    assert await process_rows(ctx, rows, failed_too=False) == 1
    assert await process_rows(ctx, rows, failed_too=True) == 2
    ins = db.calls("INSERT INTO gov_sensitive_reads_reads")
    assert ins[0][1][0] == "q1" and ins[0][1][8] == "trino-cli"


async def test_api_routes_and_admin_guard():
    db = FakeDb().when("FROM gov_sensitive_reads_client_rules", RULES).when("count\\(\\*\\)", [{"count": 0}])
    async with app_client(["gov_tags", "gov_sensitive_reads"], db=db, user="bob", run_migrations=False,
                          admins="root") as c:
        for p in ("/api/v1/gov_sensitive_reads/client-rules", "/api/v1/gov_sensitive_reads/client-rules/"):
            assert (await c.get(p)).json()["total"] == 3
        r = await c.get("/api/v1/gov_sensitive_reads/summary", params={"group_by": "tool"})
        assert r.status_code == 200 and r.json()["group_by"] == "tool"
        assert (await c.get("/api/v1/gov_sensitive_reads/summary", params={"group_by": "bogus"})).status_code == 422
        assert (await c.get("/api/v1/gov_sensitive_reads/reads")).json()["total"] == 0
        assert (await c.post("/api/v1/gov_sensitive_reads/backfill")).status_code == 403
        assert (await c.post("/api/v1/gov_sensitive_reads/client-rules",
                             json={"field": "source", "pattern": "x", "tool_name": "x"})).status_code == 403
