
import httpx
import pytest

from starkey_api.core.trino import TrinoClient, TrinoQueryError

B = "http://trino:8080"


def page(i, nxt=None, data=None, cols=True, state="RUNNING", **kw):
    d = {"id": "q1", "stats": {"state": state, "elapsedTimeMillis": 5}, **kw}
    if cols:
        d["columns"] = [{"name": "a", "type": "integer"}]
    if data is not None:
        d["data"] = data
    if nxt:
        d["nextUri"] = f"{B}/v1/statement/executing/q1/{nxt}"
    return d


def make(handler):
    log = []

    def h(req):
        log.append(req)
        return handler(req)

    return TrinoClient(B, transport=httpx.MockTransport(h)), log


def paged_handler(pages):
    def h(req):
        if req.method == "POST":
            return httpx.Response(200, json=pages[0])
        if req.method == "DELETE":
            return httpx.Response(204)
        idx = int(req.url.path.rsplit("/", 1)[1])
        return httpx.Response(200, json=pages[idx])

    return h


PAGES = [
    page(0, "1"),
    page(1, "2", data=[[1], [2]]),
    page(2, "3", data=[[3], [4]]),
    page(3, None, data=[[5]], state="FINISHED"),
]


async def test_execute_headers_and_paging():
    c, log = make(paged_handler(PAGES))
    r = await c.execute("SELECT 1", user="bob", source="starkey-x", catalog="tpch", schema="tiny",
                        client_tags=["a", "b:c"], session={"query_max_run_time": "1m"})
    assert r.rows == [[1], [2], [3], [4], [5]]
    assert [col.name for col in r.columns] == ["a"]
    assert r.state == "FINISHED" and r.error is None
    h = log[0].headers
    assert h["x-trino-user"] == "bob" and h["x-trino-source"] == "starkey-x"
    assert h["x-trino-catalog"] == "tpch" and h["x-trino-schema"] == "tiny"
    assert h["x-trino-client-tags"] == "a,b:c"
    assert h["x-trino-session"] == "query_max_run_time=1m"
    assert log[0].content == b"SELECT 1"


async def test_max_rows_cancels_remainder():
    c, log = make(paged_handler(PAGES))
    r = await c.execute("SELECT 1", max_rows=3)
    assert r.rows == [[1], [2], [3]]
    assert any(q.method == "DELETE" for q in log)


async def test_error_returned_not_raised():
    def h(req):
        return httpx.Response(200, json={"id": "q9", "stats": {"state": "FAILED"}, "error": {
            "message": "line 1:8: mismatched input", "errorCode": 1, "errorName": "SYNTAX_ERROR",
            "errorType": "USER_ERROR", "errorLocation": {"lineNumber": 1, "columnNumber": 8}}})

    c, _ = make(h)
    r = await c.execute("SELEC 1")
    assert r.error.error_name == "SYNTAX_ERROR" and (r.error.line, r.error.column) == (1, 8)
    assert r.state == "FAILED"
    with pytest.raises(TrinoQueryError):
        await c.execute_checked("SELEC 1")


async def test_timeout_cancels():
    def h(req):
        if req.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json=page(0, "1"))  # never finishes

    c, log = make(h)
    r = await c.execute("SELECT slow", timeout_s=0.2)
    assert r.error.error_name == "STARKEY_TIMEOUT"
    assert any(q.method == "DELETE" for q in log)


async def test_set_clear_session_headers():
    def h(req):
        return httpx.Response(200, json=page(0, None, state="FINISHED", updateType="SET SESSION"),
                              headers=[("X-Trino-Set-Session", "query_max_run_time=5%20m"),
                                       ("X-Trino-Clear-Session", "foo")])

    c, _ = make(h)
    r = await c.execute("SET SESSION query_max_run_time='5 m'")
    assert r.set_session == {"query_max_run_time": "5 m"}
    assert r.reset_session == ["foo"]
    assert r.update_type == "SET SESSION"


async def test_start_and_fetch_page_and_cancel():
    c, log = make(paged_handler(PAGES))
    r = await c.start("SELECT 1", max_rows=2)
    assert r.rows == [[1], [2]] and r.next_token
    r2 = await c.fetch_page("q1", r.next_token, max_rows=2)
    assert r2.rows == [[3], [4]] and r2.next_token
    bad = await c.fetch_page("q1", "nope")
    assert bad.error.error_name == "STARKEY_BAD_TOKEN"
    r3 = await c.fetch_page("q1", r2.next_token, max_rows=10)
    assert r3.rows == [[5]] and r3.next_token is None


async def test_cancel_uses_next_uri_then_query_endpoint():
    c, log = make(paged_handler(PAGES))
    r = await c.start("SELECT 1", max_rows=2)
    assert await c.cancel("q1") is True
    assert log[-1].method == "DELETE" and "/v1/statement/executing/q1/" in log[-1].url.path
    assert await c.cancel("other") is True
    assert log[-1].url.path == "/v1/query/other"
    assert r.next_token


async def test_query_info_and_rest_get():
    def h(req):
        if req.url.path == "/v1/query/zz":
            return httpx.Response(404)
        if req.url.path == "/v1/query/q1":
            return httpx.Response(200, json={"queryId": "q1", "state": "FINISHED", "query": "select 1",
                                             "session": {"user": "u", "source": "s"},
                                             "queryStats": {"elapsedTime": "1s"}, "huge": "x" * 100})
        return httpx.Response(200, json={"heapUsed": 1})

    c, _ = make(h)
    info = await c.get_query_info("q1")
    assert info["user"] == "u" and "huge" not in info
    assert await c.get_query_info("zz") is None
    assert (await c.rest_get("/v1/status"))["heapUsed"] == 1
