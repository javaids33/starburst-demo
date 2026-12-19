"""Real Postgres + live Trino crawl (skipped without STARKEY_TEST_DATABASE_URL / reachable Trino)."""

import httpx
import pytest

from starkey_api.core.trino import TrinoClient
from starkey_api.features.nl2sql_context.service import Nl2SqlContextService
from starkey_api.features.nl2sql_context.worker import process_once
from starkey_api.testing import make_ctx

pytestmark = pytest.mark.pg_features("nl2sql_context")


def _trino_up() -> bool:
    try:
        return httpx.get("http://localhost:8080/v1/info", timeout=1).status_code == 200
    except httpx.HTTPError:
        return False


async def test_crawl_live_and_prompt(pg_db, monkeypatch):
    if not _trino_up():
        pytest.skip("trino not reachable")
    monkeypatch.setenv("STARKEY_NL2SQL_EXCLUDE_CATALOGS", "iceberg,postgres,memory,tpcds,lakehouse,delta,duckdb")
    trino = TrinoClient("http://localhost:8080")
    try:
        ctx = make_ctx(db=pg_db, trino=trino)
        res = await process_once(ctx)
        assert "tpch" in res["catalogs"]
        out = await Nl2SqlContextService(ctx).prompt("revenue per customer nation", "tpch", "tiny", 800)
        assert len(out["context"]) <= 3200 and out["tables"]
        assert all(t.startswith("tpch.tiny.") for t in out["tables"])
        assert "CREATE TABLE tpch.tiny." in out["context"]
        again = await process_once(ctx)  # idempotent
        assert again["tables"] == res["tables"]
        n = await pg_db.fetchval("SELECT count(*) FROM nl2sql_context_tables WHERE fqn LIKE 'tpch.tiny.%'")
        assert n == 8
    finally:
        await trino.aclose()
