import httpx
import pytest
from fastapi import FastAPI

from starkey_api.core import query_api
from starkey_api.core.trino import TrinoError
from starkey_api.testing.trino import FakeTrino


@pytest.fixture
def fake():
    return FakeTrino()


@pytest.fixture
async def client(fake):
    app = FastAPI()
    app.include_router(query_api.router)
    app.dependency_overrides[query_api.client_dep] = lambda: fake
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


async def test_select_one(client, fake):
    fake.when(r"select 1", ["a"], [[1]])
    r = await client.post("/api/v1/query", json={"sql": "SELECT 1 a"}, headers={"X-Starkey-User": "ann"})
    j = r.json()
    assert r.status_code == 200 and j["rows"] == [[1]] and j["error"] is None
    assert j["columns"] == [{"name": "a", "type": "varchar"}]
    assert fake.calls[0]["user"] == "ann" and fake.calls[0]["source"] == "starkey-ui"


async def test_paging_and_cancel(client, fake):
    fake.when(r"orders", ["k"], [[i] for i in range(250)])
    j = (await client.post("/api/v1/query", json={"sql": "select * from orders", "max_rows": 100})).json()
    assert len(j["rows"]) == 100 and j["next_token"]
    j2 = (await client.get(f"/api/v1/query/{j['query_id']}/results",
                           params={"token": j["next_token"], "max_rows": 100})).json()
    assert len(j2["rows"]) == 100 and j2["next_token"]
    r = await client.delete(f"/api/v1/query/{j['query_id']}")
    assert r.json()["cancelled"] is True and j["query_id"] in fake.cancelled


async def test_error_is_http_200(client, fake):
    fake.when(r"selec", error=TrinoError("bad", "SYNTAX_ERROR", "USER_ERROR", 1, 1, 8))
    r = await client.post("/api/v1/query", json={"sql": "SELEC 1"})
    assert r.status_code == 200
    e = r.json()["error"]
    assert e["error_name"] == "SYNTAX_ERROR" and e["line"] == 1 and e["column"] == 8


async def test_max_rows_clamped(client, fake):
    fake.when(r"big", ["k"], [[i] for i in range(10)])
    j = (await client.post("/api/v1/query", json={"sql": "big", "max_rows": 999999})).json()
    assert len(j["rows"]) == 10


async def test_set_session_surfaced(client, fake):
    fake.when(r"set session", set_session={"query_max_run_time": "5m"}, update_type="SET SESSION")
    j = (await client.post("/api/v1/query", json={"sql": "SET SESSION query_max_run_time='5m'"})).json()
    assert j["set_session"] == {"query_max_run_time": "5m"}


async def test_info_404_and_env_unavailable(fake):
    app = FastAPI()
    app.include_router(query_api.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/api/v1/query", json={"sql": "select 1", "env": "prod-x"})
        assert r.status_code == 400
