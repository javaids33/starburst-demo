"""Policy applied at load time: denied columns/rows never enter DuckDB; policy_version reaches the heartbeat."""

from __future__ import annotations

import asyncio
import json

import duckdb
import httpx
import pyarrow as pa

from dlsidecar.config import TablePolicy, parse_table_policies
from dlsidecar.iceberg.manager import IcebergManager
from dlsidecar.iceberg.reader import IcebergReader, apply_policy
from dlsidecar.starkey_reporter import StarkeyReporter

RAW = pa.table({
    "id": [1, 2, 3, 4],
    "email": ["a@x.com", "b@x.com", "c@x.com", "d@x.com"],
    "ssn": ["111", "222", "333", "444"],
    "region": ["us", "eu", "us", "eu"],
})
SELECT_SQL = "SELECT id, to_hex(sha256(to_utf8(email))) AS email, region FROM iceberg.s.t WHERE region = 'us'"


def test_select_filter_applied_before_duckdb():
    pol = TablePolicy.from_compiled({"schema": "s", "table": "t", "select_sql": SELECT_SQL}, "v1")
    out = apply_policy(RAW, pol)
    assert "ssn" not in out.column_names
    assert out.column("id").to_pylist() == [1, 3]
    emails = out.column("email").to_pylist()
    assert all("@" not in e and len(e) == 64 for e in emails)
    con = duckdb.connect(":memory:")
    con.register("t", out)
    assert con.execute("SELECT count(*) FROM t").fetchone()[0] == 2
    assert pol.policy_version == "v1"


def test_select_list_plus_filter_option():
    pol = TablePolicy(schema="s", table="t", select="id, region", filter="region = 'eu'")
    out = apply_policy(RAW, pol)
    assert out.column_names == ["id", "region"]
    assert out.column("id").to_pylist() == [2, 4]


def test_no_policy_is_passthrough():
    assert apply_policy(RAW, TablePolicy(schema="s", table="t")) is RAW


def test_parse_settings_json_with_default_version():
    raw = json.dumps([{"schema": "s", "table": "t", "select": "id", "filter": "id > 1"}])
    (p,) = parse_table_policies(raw, default_version="vX")
    assert p.policy_version == "vX" and p.filter == "id > 1"


class _FakeReader(IcebergReader):
    def __init__(self):
        super().__init__(catalog=object())

    def load_with_policy(self, policy, *, snapshot_id=None):
        return apply_policy(RAW, policy), 42


def test_manager_loads_and_heartbeat_reports_policy_version():
    mgr = IcebergManager()
    loaded: dict[str, pa.Table] = {}
    pol = TablePolicy.from_compiled({"schema": "s", "table": "t", "select_sql": SELECT_SQL}, "abc123")
    mgr.load_policy_tables(_FakeReader(), loaded.__setitem__, [pol])
    assert loaded["t"].num_rows == 2 and "ssn" not in loaded["t"].column_names

    beats: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/register"):
            return httpx.Response(200, json={"pod_id": "p1"})
        beats.append(json.loads(req.content))
        return httpx.Response(200, json={})

    async def go():
        rep = StarkeyReporter(tenant="t", name="n", state_provider=mgr.policy_state)
        assert isinstance(rep, StarkeyReporter)
        return await rep._collect_tables()

    tables = asyncio.run(go())
    assert tables[0]["policy_version"] == "abc123"
    assert tables[0]["loaded_rows"] == 2 and tables[0]["served_snapshot_id"] == 42


def test_failed_table_does_not_block_others():
    mgr = IcebergManager()

    class R(_FakeReader):
        def load_with_policy(self, policy, *, snapshot_id=None):
            if policy.table == "bad":
                raise RuntimeError("boom")
            return super().load_with_policy(policy)

    got: dict = {}
    pols = [TablePolicy(schema="s", table="bad"), TablePolicy(schema="s", table="t", select="id")]
    state = mgr.load_policy_tables(R(), got.__setitem__, pols)
    assert [s["table"] for s in state] == ["t"]
