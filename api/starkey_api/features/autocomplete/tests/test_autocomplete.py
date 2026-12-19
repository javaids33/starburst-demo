from __future__ import annotations

import time

import pytest

from starkey_api.features.autocomplete import metadata
from starkey_api.features.autocomplete.tokenizer import analyze, find_tables
from starkey_api.testing import FakeDb, FakeTrino, app_client


@pytest.fixture(autouse=True)
def _clear():
    metadata.CACHE.clear()
    metadata.USAGE_CACHE.clear()


def make_trino() -> FakeTrino:
    t = FakeTrino()
    t.when(r"system\.metadata\.catalogs", ["catalog_name"], [["iceberg"], ["icecream"], ["postgres"], ["system"]])
    t.when(r'"iceberg"\.information_schema\.schemata', ["schema_name"], [["demo"], ["sales"]])
    t.when(r"information_schema\.tables.*'demo'", ["table_name", "table_type"],
           [["t", "BASE TABLE"], ["u", "BASE TABLE"], ["v", "VIEW"]])
    t.when(r"information_schema\.columns.*table_name = 't'", ["column_name", "data_type"],
           [["id", "bigint"], ["amount", "double"], ["Region", "varchar"]])
    t.when(r"information_schema\.columns.*table_name = 'u'", ["column_name", "data_type"], [["uid", "bigint"]])
    t.when(r"SHOW FUNCTIONS", ["Function", "Return Type"], [["sum", "bigint"], ["substr", "varchar"],
                                                    ["sum", "double"]])
    return t


def labels(r):
    return [x["label"] for x in r.json()]


async def get(c, **params):
    r = await c.get("/api/v1/autocomplete/suggest", params=params)
    assert r.status_code == 200, r.text
    return r


def test_tokenizer_basics():
    c = analyze("SELECT * FROM ice", "ice", None)
    assert c.table_context and c.last == "ice" and c.qualifier == ()
    c = analyze("SELECT * FROM iceberg.demo.", "", None)
    assert c.qualifier == ("iceberg", "demo") and c.last == ""
    c = analyze("SELECT x. FROM iceberg.demo.t x", "", 9)
    assert c.qualifier == ("x",) and not c.table_context
    c = analyze("SELECT a FROM t WHERE ", "", None)
    assert not c.table_context and c.clause == "where"
    c = analyze("SELECT 'from ' || b", "b", None)
    assert not c.table_context
    c = analyze("", "iceb", None)
    assert c.last == "iceb"


def test_find_tables_aliases_and_commas():
    ts = find_tables("select * from a.b.t x, \"w\" ww join u on 1=1 where 1=1")
    assert [(t.parts, t.alias) for t in ts] == [(("a", "b", "t"), "x"), (("w",), "ww"), (("u",), None)]
    ts = find_tables("select * from t where x=1")
    assert ts[0].alias is None


async def test_catalog_prefix_usage_ranks_first():
    db = FakeDb().when("FROM usage_popularity", [{"fqn": "iceberg.demo.t", "reads_30d": 50}])
    async with app_client(["autocomplete"], db=db, trino=make_trino()) as c:
        r = await get(c, prefix="ice", context_sql="SELECT * FROM ice")
        assert labels(r)[:2] == ["iceberg", "icecream"]
        assert r.json()[0]["kind"] == "catalog" and r.json()[0]["usage_count"] == 50


async def test_schema_and_table_continuations():
    async with app_client(["autocomplete"], db=FakeDb(), trino=make_trino()) as c:
        r = await get(c, context_sql="SELECT * FROM iceberg.")
        assert labels(r) == ["demo", "sales"] and {x["kind"] for x in r.json()} == {"schema"}
        r = await get(c, context_sql="SELECT * FROM iceberg.demo.")
        assert labels(r) == ["t", "u", "v"] and {x["kind"] for x in r.json()} == {"table"}
        # default catalog/schema, no qualifier
        r = await get(c, prefix="t", context_sql="SELECT * FROM t", catalog="iceberg", schema="demo")
        assert labels(r)[0] == "t"


async def test_alias_columns_and_select_list():
    async with app_client(["autocomplete"], db=FakeDb(), trino=make_trino()) as c:
        sql = "SELECT x. FROM iceberg.demo.t x JOIN iceberg.demo.u y ON 1=1"
        r = await get(c, context_sql=sql, cursor=9)
        assert sorted(labels(r)) == ["Region", "amount", "id"] and {x["kind"] for x in r.json()} == {"column"}
        assert next(x for x in r.json() if x["label"] == "id")["detail"] == "bigint"
        # unqualified in SELECT list: columns of all FROM tables come before keywords
        sql = "SELECT am FROM iceberg.demo.t x JOIN iceberg.demo.u y ON 1=1"
        r = await get(c, prefix="am", context_sql=sql, cursor=9)
        assert labels(r)[0] == "amount"
        r = await get(c, prefix="", context_sql="SELECT  FROM iceberg.demo.u", cursor=7)
        assert "uid" in labels(r) and "sum" in labels(r) and "SELECT" in labels(r)
        # 3-part and default-catalog 2-part refs
        r = await get(c, context_sql="SELECT iceberg.demo.u. FROM iceberg.demo.u", cursor=22)
        assert labels(r) == ["uid"]
        r = await get(c, context_sql="SELECT demo.u. FROM demo.u", cursor=14, catalog="iceberg")
        assert labels(r) == ["uid"]


async def test_usage_ranks_popular_table_and_user_bonus():
    db = (
        FakeDb()
        .when("FROM usage_popularity", [{"fqn": "iceberg.demo.u", "reads_30d": 100},
                                         {"fqn": "iceberg.demo.t", "reads_30d": 3}])
        .when("user_name = %s AND day", [{"fqn": "iceberg.demo.t"}])
    )
    async with app_client(["autocomplete"], db=db, trino=make_trino(), user="alice") as c:
        r = await get(c, context_sql="SELECT * FROM iceberg.demo.")
        assert labels(r)[:3] == ["u", "t", "v"]
    db = FakeDb().when("FROM usage_popularity", [{"fqn": "iceberg.demo.t", "reads_30d": 1}]).when(
        "usage_column_daily", [{"column_name": "amount", "reads": 40}])
    async with app_client(["autocomplete"], db=db, trino=make_trino()) as c:
        r = await get(c, context_sql="SELECT x. FROM iceberg.demo.t x", cursor=9)
        assert labels(r)[0] == "amount"


async def test_works_without_usage_data_alphabetical():
    class Boom(FakeDb):
        async def fetch(self, sql, *a):
            raise RuntimeError("relation usage_popularity does not exist")

    async with app_client(["autocomplete"], db=Boom(), trino=make_trino()) as c:
        r = await get(c, context_sql="SELECT * FROM iceberg.demo.")
        assert labels(r) == ["t", "u", "v"]
        assert all(x["usage_count"] == 0 for x in r.json())


async def test_cache_warm_fast_and_refresh():
    trino = make_trino()
    async with app_client(["autocomplete"], db=FakeDb(), trino=trino) as c:
        await get(c, context_sql="SELECT * FROM iceberg.demo.")
        n = len(trino.calls)
        t0 = time.perf_counter()
        await get(c, context_sql="SELECT * FROM iceberg.demo.")
        assert (time.perf_counter() - t0) < 0.3
        assert len(trino.calls) == n  # served from cache
        assert (await c.post("/api/v1/autocomplete/refresh")).json() == {"status": "ok"}
        await get(c, context_sql="SELECT * FROM iceberg.demo.")
        assert len(trino.calls) > n
        assert all(x["source"] == "starkey-internal" for x in trino.calls)


async def test_ttl_expiry():
    now = [0.0]
    cache = metadata.TtlCache(clock=lambda: now[0])
    cache.put("k", 1, 60)
    assert cache.get("k") == 1
    now[0] = 61
    assert cache.get("k") is None


async def test_quoting_and_unsafe_idents():
    t = make_trino()
    async with app_client(["autocomplete"], db=FakeDb(), trino=t) as c:
        r = await get(c, context_sql="SELECT x. FROM iceberg.demo.t x", cursor=9)
        assert next(x for x in r.json() if x["label"] == "Region")["insert_text"] == '"Region"'
        r = await get(c, context_sql='SELECT * FROM "bad;cat".')
        assert r.json() == []
