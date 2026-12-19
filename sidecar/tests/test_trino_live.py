"""Trino 484 (public) compatibility: unit tests with a mock transport + integration tests against the shared stack.

Integration tests need Trino at STARKEY_TEST_TRINO_URL (default http://localhost:8080) and are marked `integration`.
Run: python -m pytest tests/test_trino_live.py -m integration
"""

import os

os.environ.setdefault("STARKEY_MODE", "dev")
os.environ.setdefault("STARKEY_STARBURST_ENABLED", "true")

import httpx
import pytest

from starkey.config import settings
from starkey.engine.duckdb_engine import DuckDBEngine
from starkey.engine.query_router import Engine, QueryRouter
from starkey.sources.starburst import StarburstSource, TrinoHttpClient, TrinoQueryError, _parse_session

TRINO_URL = os.environ.get("STARKEY_TEST_TRINO_URL", "http://localhost:8080")


def _mock_client(handler, **kw) -> TrinoHttpClient:
    return TrinoHttpClient("trino", 8080, transport=httpx.MockTransport(handler), **kw)


# ── unit ────────────────────────────────────────────────────────────────

def test_headers_and_paging_and_rebase():
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.method == "POST":
            return httpx.Response(200, json={"id": "q1", "nextUri": "http://internal-host:9999/v1/statement/executing/q1/1"})
        if req.url.path.endswith("/1"):
            return httpx.Response(200, json={
                "id": "q1", "columns": [{"name": "a", "type": "bigint"}, {"name": "b", "type": "varchar"}],
                "data": [[1, "x"]], "nextUri": "http://internal-host:9999/v1/statement/executing/q1/2"})
        return httpx.Response(200, json={"id": "q1", "data": [[2, None]]})

    c = _mock_client(handler, tenant="acme", catalog="iceberg", schema="demo", token="tok", session={"query_max_run_time": "5m"})
    res = c.execute("SELECT a, b FROM t;")
    assert res.rows == [[1, "x"], [2, None]] and res.pages == 3 and res.query_id == "q1"
    assert seen[0].content == b"SELECT a, b FROM t"  # trailing ';' stripped
    h = seen[0].headers
    assert h["x-trino-source"] == "starkey"
    assert h["x-trino-client-tags"] == "starkey,acme"
    assert h["x-trino-user"] == "starkey"
    assert h["x-trino-catalog"] == "iceberg" and h["x-trino-schema"] == "demo"
    assert h["x-trino-session"] == "query_max_run_time=5m"
    assert h["authorization"] == "Bearer tok"
    assert all(r.url.host == "trino" for r in seen)  # nextUri rebased
    tbl = res.fetch_arrow_table()
    assert tbl.column_names == ["a", "b"] and tbl.num_rows == 2


def test_no_authorization_without_token():
    c = _mock_client(lambda r: httpx.Response(200, json={"id": "q"}))
    assert "Authorization" not in c.headers()


def test_error_payload_raises():
    def handler(req):
        return httpx.Response(200, json={"id": "q9", "error": {"message": "line 1:1: boom", "errorName": "SYNTAX_ERROR"}})

    with pytest.raises(TrinoQueryError) as ei:
        _mock_client(handler).execute("SELEC")
    assert ei.value.error_name == "SYNTAX_ERROR" and ei.value.query_id == "q9"


def test_retry_on_503():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503)
        return httpx.Response(200, json={"id": "q", "columns": [{"name": "x", "type": "integer"}], "data": [[1]]})

    assert _mock_client(handler).execute("select 1").rows == [[1]]
    assert calls["n"] == 3


def test_max_rows_truncates_and_cancels():
    deleted = []

    def handler(req):
        if req.method == "DELETE":
            deleted.append(str(req.url))
            return httpx.Response(204)
        return httpx.Response(200, json={"id": "q", "columns": [{"name": "x", "type": "bigint"}],
                                         "data": [[i] for i in range(10)], "nextUri": "http://trino:8080/v1/statement/executing/q/1"})

    res = _mock_client(handler).execute("select x", max_rows=3)
    assert len(res.rows) == 3 and deleted


def test_arrow_types():
    def handler(req):
        return httpx.Response(200, json={"id": "q", "columns": [
            {"name": "d", "type": "decimal(10,2)"}, {"name": "f", "type": "double"}, {"name": "dt", "type": "date"},
            {"name": "bo", "type": "boolean"}], "data": [["1.50", 2.5, "2024-01-01", True], [None, "NaN", None, None]]})

    t = _mock_client(handler).execute("x").fetch_arrow_table()
    assert str(t.schema.field("d").type) == "decimal128(10, 2)"
    assert t.schema.field("dt").type == "string"
    assert t.num_rows == 2


def test_parse_session():
    assert _parse_session("a=1, b=2") == {"a": "1", "b": "2"}
    assert _parse_session("") == {}


def test_routing_paths_and_hint_strip():
    r = QueryRouter(owned_namespaces={"mine"}, s3_buckets=[], scan_threshold=10**12)
    b = r.route("/*+ ENGINE(starburst) */ SELECT * FROM iceberg.demo.t")
    assert b.engine == Engine.TRINO_FEDERATED and "ENGINE" not in b.local_sql
    d = r.route("SELECT regionkey, count(*) FROM iceberg.demo.t GROUP BY regionkey")
    assert d.engine == Engine.TRINO_FEDERATED


# ── integration ─────────────────────────────────────────────────────────

def _trino_up() -> bool:
    try:
        return httpx.get(f"{TRINO_URL}/v1/info", timeout=3).status_code == 200
    except Exception:
        return False


@pytest.fixture
def live_client():
    host, port = TRINO_URL.split("//")[1].split(":")
    c = TrinoHttpClient(host, int(port), tenant="trinospike", catalog="iceberg", schema="demo")
    yield c
    c.close()


@pytest.mark.integration
@pytest.mark.skipif(not _trino_up(), reason="Trino not reachable")
class TestLive:
    def test_hinted_query(self, live_client):
        r = QueryRouter(owned_namespaces={"mine"}, s3_buckets=[], scan_threshold=10**12)
        plan = r.route("/*+ ENGINE(starburst) */ SELECT count(*) FROM iceberg.demo.t")
        assert plan.engine == Engine.TRINO_FEDERATED
        res = live_client.execute(plan.local_sql)
        assert res.rows[0][0] == 25

    def test_heavy_scan_path_d(self, live_client):
        r = QueryRouter(owned_namespaces={"mine"}, s3_buckets=[], scan_threshold=10**12)
        sql = "SELECT regionkey, count(*) AS n FROM iceberg.demo.t GROUP BY regionkey ORDER BY regionkey"
        assert r.route(sql).engine == Engine.TRINO_FEDERATED
        res = live_client.execute(sql)
        assert sum(row[1] for row in res.rows) == 25

    def test_large_result_pages(self, live_client):
        res = live_client.execute("SELECT orderkey, comment FROM tpch.sf1.orders LIMIT 100000")
        assert len(res.rows) == 100000 and res.pages > 3
        assert res.fetch_arrow_table().num_rows == 100000

    def test_error_surfaces(self, live_client):
        with pytest.raises(TrinoQueryError):
            live_client.execute("SELECT * FROM iceberg.demo.no_such_table_xyz")

    def test_engine_integration_and_query_events(self, monkeypatch, live_client):
        host, port = TRINO_URL.split("//")[1].split(":")
        monkeypatch.setattr(settings, "starburst_host", host)
        monkeypatch.setattr(settings, "starburst_port", int(port))
        monkeypatch.setattr(settings, "starburst_tls_enabled", False)
        monkeypatch.setattr(settings, "starburst_catalog", "iceberg")
        monkeypatch.setattr(settings, "starburst_schema", "demo")
        monkeypatch.setattr(settings, "tenant_id", "trinospike")
        import asyncio

        engine = DuckDBEngine()
        engine.startup()
        src = StarburstSource(engine)
        asyncio.run(src.connect())
        try:
            res = engine.execute("SELECT count(*) FROM iceberg.demo.t", engine_label="trino_federated")
            assert res.fetch_arrow_table().to_pydict()["_col0"] == [25]
            # local DuckDB still works
            assert engine.execute("SELECT 42").fetchall() == [(42,)]
            assert asyncio.run(src.health_check())["healthy"] is True
        finally:
            asyncio.run(src.disconnect())
            engine.shutdown()
