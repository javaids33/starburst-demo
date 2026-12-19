from __future__ import annotations

from datetime import UTC, datetime

from console_api.testing import FakeDb, app_client

ORD, CUS = "iceberg.m.orders", "iceberg.m.customer"


def grouped(sql, args):
    if "AS pkey" in sql:  # partner roll-up
        return [{"partner": CUS, "pkey": "", "queries": 9, "users": 4, "last_seen": datetime.now(UTC),
                 "user_names": ["a", "b"]}]
    if "f.kind = %s" in sql and args[0] == "join":
        return [{"partner": CUS, "pkey": "custkey = custkey", "queries": 9, "users": 4,
                 "last_seen": datetime.now(UTC), "user_names": ["a", "b"]}]
    return []


def make_db():
    db = FakeDb()
    db.when(r"FROM usage_insights_facts f WHERE f.kind = %s", grouped)
    db.when(r"SELECT DISTINCT fqn FROM usage_insights_facts", [{"fqn": ORD}, {"fqn": CUS}])
    db.when(r"count\(DISTINCT f.user_name\)::int AS users, coalesce", [{"users": 4, "queries": 12}])
    return db


async def test_insights_endpoint_shape_and_trailing_slash():
    async with app_client(["usage_insights"], db=make_db(), user="a") as c:
        for p in (f"/api/v1/usage_insights/tables/{ORD}/insights", f"/api/v1/usage_insights/tables/{ORD}/insights/"):
            r = await c.get(p)
            assert r.status_code == 200, r.text
            j = r.json()
            assert j["fqn"] == ORD and j["k"] == 3 and j["restricted"] is False
            assert j["partners"][0]["partner"] == CUS and j["joins"][0]["condition"] == "custkey = custkey"
            assert j["summary"] == {"queries": 12, "users": 4, "insufficient_data": False}
            assert j["scope"]["admin"] is False


async def test_unreadable_table_is_restricted_without_querying_patterns():
    db = make_db()
    async with app_client(["usage_insights"], db=db, user="a") as c:
        r = await c.get("/api/v1/usage_insights/tables/iceberg.hr.salaries/insights")
    assert r.json()["restricted"] is True and r.json()["partners"] == []
    assert not db.calls(r"FROM usage_insights_facts f WHERE")


async def test_only_admins_can_lower_k():
    db = make_db()
    async with app_client(["usage_insights"], db=db, user="a", admins="root") as c:
        j = (await c.get(f"/api/v1/usage_insights/tables/{ORD}/insights", params={"min_users": 1})).json()
        assert j["k"] == 3
    async with app_client(["usage_insights"], db=make_db(), user="root", admins="root") as c:
        j = (await c.get(f"/api/v1/usage_insights/tables/{ORD}/insights", params={"min_users": 1})).json()
        assert j["k"] == 1 and j["scope"]["admin"] is True


async def test_suggest_joins_endpoint_and_validation():
    async with app_client(["usage_insights"], db=make_db(), user="a") as c:
        r = await c.get("/api/v1/usage_insights/suggest/joins", params={"left": ORD, "right": CUS})
        assert r.status_code == 200
        j = r.json()
        assert j["total"] == 1 and j["items"][0]["left_column"] == "custkey" and j["items"][0]["users"] == 4
        bad = await c.get("/api/v1/usage_insights/suggest/joins", params={"left": "orders", "right": CUS})
        assert bad.status_code == 422
        bad = await c.get("/api/v1/usage_insights/tables/orders/insights")
        assert bad.status_code == 422


async def test_editor_suggest_returns_bare_list_and_empty_outside_context():
    async with app_client(["usage_insights"], db=make_db(), user="a") as c:
        r = await c.post("/api/v1/usage_insights/suggest", json={"sql": "SELECT 1", "cursor": 8})
        assert r.status_code == 200 and r.json() == []
        sql = "SELECT * FROM iceberg.m.orders o JOIN iceberg.m.customer c ON "
        r = await c.post("/api/v1/usage_insights/suggest", json={"sql": sql, "cursor": len(sql)})
        assert r.json()[0]["label"] == "o.custkey = c.custkey"
