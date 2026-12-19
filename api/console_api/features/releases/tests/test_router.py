# ruff: noqa: E501
from console_api.testing.db import FakeDb, app_client


async def test_admin_guard_and_validation():
    db = FakeDb()
    async with app_client(["releases"], db=db, user="bob", admins="alice") as c:
        for path in ("approve", "unschedule", "apply", "rollback"):
            assert (await c.post(f"/api/v1/releases/1/{path}")).status_code == 403
        assert (await c.post("/api/v1/releases/1/schedule", json={"window_start": "2030-01-01T00:00:00Z"})).status_code == 403
        r = await c.post("/api/v1/releases", json={"name": "x", "source_kind": "bogus", "source": {}})
        assert r.status_code == 422
        r = await c.post("/api/v1/releases", json={"name": "x", "source_kind": "ddl", "source": {}})
        assert r.status_code == 422
        meta = (await c.get("/api/v1/releases/meta")).json()
        assert meta["can_admin"] is False and meta["user"] == "bob"
    async with app_client(["releases"], db=db, user="alice", admins="alice") as c:
        assert (await c.get("/api/v1/releases/meta")).json()["can_admin"] is True
        assert (await c.get("/api/v1/releases/99")).status_code == 404
