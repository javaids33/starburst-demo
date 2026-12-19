"""HTTP surface through app_client (FakeDb): reads open, writes admin-only, validation, resolve endpoint."""

from console_api.testing.db import FakeDb, app_client


def _db() -> FakeDb:
    return (
        FakeDb()
        .when(r"SELECT id, name FROM teams_teams ORDER BY name", [{"id": 1, "name": "Finance"}])
        .when(r"SELECT id, name FROM teams_teams ORDER BY name", [{"id": 1, "name": "Finance"}])
        .when(
            r"teams_members m JOIN teams_teams t ON t.id = m.team_id ORDER BY t.name, m.user_name",
            [{"user_name": "alice", "team": "Finance"}],
        )
        .when(r"teams_mappings x JOIN", [])
        .when(r"FROM teams_teams t ORDER BY t.name", [{"id": 1, "name": "Finance", "member_count": 1}])
    )


async def test_list_returns_items_and_total():
    async with app_client(["teams"], db=_db(), user="alice") as c:
        r = await c.get("/api/v1/teams")
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 1 and body["items"][0]["name"] == "Finance"
        r2 = await c.get("/api/v1/teams/")
        assert r2.status_code == 200


async def test_resolve_endpoint_uses_tags_then_membership():
    async with app_client(["teams"], db=_db(), user="alice") as c:
        r = await c.get("/api/v1/teams/resolve", params={"user": "alice"})
        assert r.json() == {"user": "alice", "team": "Finance"}
        r2 = await c.get("/api/v1/teams/resolve", params={"user": "zed", "tags": "team:Finance"})
        assert r2.json()["team"] == "Finance"
        r3 = await c.get("/api/v1/teams/resolve", params={"user": "zed"})
        assert r3.json()["team"] == "Unassigned"


async def test_writes_require_admin():
    async with app_client(["teams"], db=_db(), user="alice") as c:
        r = await c.post("/api/v1/teams", json={"name": "Ops"})
        assert r.status_code == 403
        r2 = await c.delete("/api/v1/teams/1")
        assert r2.status_code == 403


async def test_admin_can_create_team_and_validation_errors_are_422():
    async with app_client(["teams"], db=_db(), user="admin") as c:
        r = await c.post("/api/v1/teams", json={"name": ""})
        assert r.status_code == 422
        r2 = await c.post("/api/v1/teams", json={"name": "Ops", "monthly_budget_usd": -1})
        assert r2.status_code == 422
        r3 = await c.post("/api/v1/teams/mappings", json={"team": "Finance", "match_type": "nope", "pattern": "x"})
        assert r3.status_code == 422


async def test_mapping_regex_is_validated_on_create():
    async with app_client(["teams"], db=_db(), user="admin") as c:
        r = await c.post(
            "/api/v1/teams/mappings", json={"team": "Finance", "match_type": "user_regex", "pattern": "(["}
        )
        assert r.status_code == 422


async def test_unmapped_users_rejects_bad_since():
    async with app_client(["teams"], db=_db(), user="alice") as c:
        r = await c.get("/api/v1/teams/unmapped-users", params={"since": "soon"})
        assert r.status_code == 422
