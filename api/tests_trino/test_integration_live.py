import asyncio

import pytest

from console_api.core.trino import TrinoClient

pytestmark = pytest.mark.integration


@pytest.fixture
async def live():
    c = TrinoClient("http://localhost:8080")
    try:
        await c.rest_get("/v1/info")
    except Exception:
        pytest.skip("Trino not reachable")
    yield c
    await c.aclose()


async def test_select_paging_syntax_session(live):
    r = await live.execute("SELECT 1 a", source="console-internal")
    assert r.rows == [[1]]
    s = await live.start("SELECT * FROM tpch.sf1.orders", max_rows=100, source="console-internal")
    assert len(s.rows) == 100 and s.next_token
    p = await live.fetch_page(s.query_id, s.next_token, 100)
    assert len(p.rows) == 100
    await live.cancel(s.query_id)
    e = await live.execute("SELEC 1", source="console-internal")
    assert e.error.line == 1 and e.error.column is not None
    ss = await live.execute("SET SESSION query_max_run_time = '5m'", source="console-internal")
    assert ss.set_session.get("query_max_run_time") == "5m"


async def test_timeout_cancels(live):
    r = await live.execute("SELECT count(*) FROM tpch.sf100.lineitem l JOIN tpch.sf100.orders o "
                           "ON l.orderkey = o.orderkey", source="console-internal", timeout_s=3)
    assert r.error.error_name == "CONSOLE_TIMEOUT"
    await asyncio.sleep(1.5)
    info = await live.get_query_info(r.query_id)
    assert info["state"] in ("FAILED", "FINISHED")
