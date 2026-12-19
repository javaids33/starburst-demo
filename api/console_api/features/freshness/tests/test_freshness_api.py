from __future__ import annotations

from datetime import UTC, datetime, timedelta

from console_api.testing import FakeDb, app_client

NOW = datetime.now(UTC)


def row(t, ts, **kw):
    r = {"catalog": "iceberg", "schema_name": "demo", "table_name": t, "kind": "table", "last_data_change_at": ts,
         "last_snapshot_id": 1, "last_writer": "alice", "last_query_id": "q", "source": "event",
         "last_checked_at": NOW, "dropped": False}
    r.update(kw)
    return r


async def test_list_get_and_settings():
    db = FakeDb().when(r"FROM freshness_tables", [row("t", NOW - timedelta(hours=3))]).when(
        r"FROM freshness_settings", [])
    async with app_client(["freshness"], db=db, user="admin", run_migrations=False) as c:
        for path in ("/api/v1/freshness", "/api/v1/freshness/"):
            r = await c.get(path, params={"catalog": "iceberg", "stale_minutes": 60})
            assert r.status_code == 200, r.text
            j = r.json()
            assert j["total"] == 1 and j["items"][0]["fqn"] == "iceberg.demo.t"
            assert 170 < j["items"][0]["age_minutes"] < 190
        r = await c.get("/api/v1/freshness/iceberg/demo/t")
        assert r.json()["last_writer"] == "alice"
        assert (await c.get("/api/v1/freshness/iceberg/demo/missing")).status_code == 404
        assert (await c.get("/api/v1/freshness/settings")).json()["stamp_comments"] is False
        r = await c.put("/api/v1/freshness/settings", json={"stamp_comments": True, "stamp_schemas": [" Demo "]})
        assert r.status_code == 200


async def test_admin_guard():
    db = FakeDb()
    async with app_client(["freshness"], db=db, user="bob", run_migrations=False) as c:
        assert (await c.post("/api/v1/freshness/refresh")).status_code == 403
        assert (await c.get("/api/v1/freshness/settings")).status_code == 403
        assert (await c.put("/api/v1/freshness/settings", json={})).status_code == 403


async def test_service_registered():
    async with app_client(["freshness"], db=FakeDb(), run_migrations=False) as c:
        svc = c.ctx.registry.service("freshness")
        assert svc is not None
        assert await svc.get("bad") is None


async def test_backing_tables_hidden_by_default_and_search():
    db = FakeDb().when(r"FROM freshness_tables", [row("mv1", NOW), row("mv1__v4", NOW)])
    async with app_client(["freshness"], db=db, user="bob", run_migrations=False) as c:
        j = (await c.get("/api/v1/freshness", params={"q": "mv_1%"})).json()
        assert j["items"][1]["internal"] is True and j["items"][0]["internal"] is False
        sql, args = [e for e in db.executed if "FROM freshness_tables" in e[0]][-1]
        assert "table_name !~" in sql and "__v[0-9]+$" in args and r"%mv\_1\%%" in args
        await c.get("/api/v1/freshness", params={"include_internal": True})
        assert "table_name !~" not in [e for e in db.executed if "FROM freshness_tables" in e[0]][-1][0]


async def test_list_sorted_paged_with_contacts():
    rows = [row(f"t{i}", NOW - timedelta(hours=i + 1)) for i in range(5)]
    db = (
        FakeDb()
        .when(r"FROM freshness_tables", rows)
        .when(r"FROM gov_tags_contacts", [{"fqn": "iceberg.demo", "owner": "ann", "team": "growth",
                                           "oncall": None, "support_channel": None}])
    )
    async with app_client(["freshness", "gov_tags"], db=db, user="bob", run_migrations=False) as c:
        j = (await c.get("/api/v1/freshness", params={"sort": "overdue", "limit": 2, "offset": 1})).json()
        assert j["total"] == 5 and len(j["items"]) == 2 and j["limit"] == 2 and j["offset"] == 1
        assert j["items"][0]["owner"] == "ann" and j["items"][0]["team"] == "growth"
        sql = [e for e in db.executed if "FROM freshness_tables" in e[0]][-1][0]
        assert "NULLS FIRST" in sql
        j = (await c.get("/api/v1/freshness", params={"team": "Growth"})).json()
        assert j["total"] == 5
        j = (await c.get("/api/v1/freshness", params={"team": "other"})).json()
        assert j["total"] == 0
