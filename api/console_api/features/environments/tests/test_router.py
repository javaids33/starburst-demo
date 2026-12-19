"""HTTP surface through app_client: reads open, writes admin-only, strict bodies (422), local env rules."""

from console_api.testing.db import app_client

from .conftest import MemEnvDb

GOOD = {
    "name": "uat",
    "kind": "uat",
    "trino_url": "https://trino.uat.example.com",
    "api_url": "https://console.uat.example.com",
    "token_env": "CONSOLE_UAT_TOKEN",
    "air_gapped": False,
    "color": "#3b82f6",
}


async def test_seeded_local_env_is_listed_and_current():
    db = MemEnvDb()
    async with app_client(["environments"], db=db, user="alice") as c:
        r = await c.get("/api/v1/environments/envs")
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 1
        assert body["items"][0]["name"] == "dev" and body["items"][0]["is_local"] is True
        assert body["items"][0]["trino_url"] == "http://trino:8080"
        cur = await c.get("/api/v1/environments/current")
        assert cur.status_code == 200 and cur.json()["name"] == "dev"


async def test_writes_require_admin():
    db = MemEnvDb()
    async with app_client(["environments"], db=db, user="alice") as c:
        assert (await c.post("/api/v1/environments/envs", json=GOOD)).status_code == 403
        assert (await c.patch("/api/v1/environments/envs/dev", json={"color": "#000000"})).status_code == 403
        assert (await c.delete("/api/v1/environments/envs/dev")).status_code == 403


async def test_admin_crud_and_get():
    db = MemEnvDb()
    async with app_client(["environments"], db=db, user="admin") as c:
        r = await c.post("/api/v1/environments/envs", json=GOOD)
        assert r.status_code == 201, r.text
        assert r.json()["name"] == "uat" and r.json()["token_env"] == "CONSOLE_UAT_TOKEN"
        assert (await c.post("/api/v1/environments/envs", json=GOOD)).status_code == 409
        assert (await c.get("/api/v1/environments/envs/uat")).json()["kind"] == "uat"
        assert (await c.get("/api/v1/environments/envs/nope")).status_code == 404
        upd = await c.patch("/api/v1/environments/envs/uat", json={"air_gapped": True})
        assert upd.status_code == 200 and upd.json()["air_gapped"] is True
        assert (await c.delete("/api/v1/environments/envs/uat")).status_code == 200
        assert (await c.get("/api/v1/environments/envs/uat")).status_code == 404


async def test_plaintext_token_fields_are_422():
    db = MemEnvDb()
    async with app_client(["environments"], db=db, user="admin") as c:
        r = await c.post("/api/v1/environments/envs", json={**GOOD, "token": "s3cr3t"})
        assert r.status_code == 422
        r2 = await c.post("/api/v1/environments/envs", json={**GOOD, "password": "x"})
        assert r2.status_code == 422
        r3 = await c.patch("/api/v1/environments/envs/dev", json={"token": "s3cr3t"})
        assert r3.status_code == 422


async def test_token_env_must_be_a_variable_name_not_a_value():
    db = MemEnvDb()
    async with app_client(["environments"], db=db, user="admin") as c:
        r = await c.post("/api/v1/environments/envs", json={**GOOD, "token_env": "eyJhbGciOi"})
        assert r.status_code == 422


async def test_invalid_kind_name_url_and_color_are_422():
    db = MemEnvDb()
    async with app_client(["environments"], db=db, user="admin") as c:
        assert (await c.post("/api/v1/environments/envs", json={**GOOD, "kind": "staging"})).status_code == 422
        assert (await c.post("/api/v1/environments/envs", json={**GOOD, "name": "Bad Name"})).status_code == 422
        assert (await c.post("/api/v1/environments/envs", json={**GOOD, "trino_url": "ftp://x"})).status_code == 422
        assert (await c.post("/api/v1/environments/envs", json={**GOOD, "color": "blue"})).status_code == 422


async def test_local_environment_cannot_be_deleted():
    db = MemEnvDb()
    async with app_client(["environments"], db=db, user="admin") as c:
        r = await c.delete("/api/v1/environments/envs/dev")
        assert r.status_code == 409
        assert (await c.get("/api/v1/environments/envs/dev")).status_code == 200


async def test_ping_unknown_env_is_404_not_500():
    db = MemEnvDb()
    async with app_client(["environments"], db=db, user="alice") as c:
        r = await c.post("/api/v1/environments/envs/ghost/ping")
        assert r.status_code == 404
