"""End-to-end session auth against real Postgres (pg_db)."""

import pytest

from starkey_api.testing.db import app_client, make_ctx

CAROL = {"user_name": "carol", "password": "carol-pass-1"}
LOGIN_CAROL = {"user": "carol", "password": "carol-pass-1"}


def _ctx(pg_db, **kw):
    return make_ctx(db=pg_db, auth_mode="session", admins="nobody", **kw)


@pytest.mark.pg_features("auth")
async def test_bootstrap_login_users_logout(pg_db, monkeypatch):
    monkeypatch.setenv("STARKEY_ADMIN_PASSWORD", "bootstrap-pw")
    async with app_client(["auth"], ctx=_ctx(pg_db), run_migrations=False, user="mallory") as c:
        # protected route without cookie -> 401, X-Starkey-User ignored
        assert (await c.get("/api/v1/auth/me")).status_code == 401
        assert (await c.post("/api/v1/auth/login", json={"user": "admin", "password": "nope"})).status_code == 401

        r = await c.post("/api/v1/auth/login", json={"user": "admin", "password": "bootstrap-pw"})
        assert r.status_code == 200
        sc = r.headers["set-cookie"].lower()
        assert "starkey_session=" in sc and "httponly" in sc and "samesite=lax" in sc
        me = (await c.get("/api/v1/auth/me")).json()
        assert me["user"] == "admin" and me["roles"] == ["admin"] and me["auth_mode"] == "session"

        # create a normal user, who is 403 on admin routes
        r = await c.post("/api/v1/auth/users", json=CAROL)
        assert r.status_code == 201 and r.json()["roles"] == ["user"] and "password" not in str(r.json())
        assert (await c.post("/api/v1/auth/users", json=CAROL)).status_code == 409
        assert (await c.get("/api/v1/auth/users")).json()["total"] == 2

        admin_cookie = c.cookies.get("starkey_session")
        c.cookies.clear()
        assert (await c.post("/api/v1/auth/login", json=LOGIN_CAROL)).status_code == 200
        assert (await c.get("/api/v1/auth/me")).json()["is_admin"] is False
        assert (await c.get("/api/v1/auth/users")).status_code == 403

        # admin disables carol -> her session dies
        carol_cookie = c.cookies.get("starkey_session")
        c.cookies.clear()
        c.cookies.set("starkey_session", admin_cookie)
        assert (await c.patch("/api/v1/auth/users/carol", json={"disabled": True})).status_code == 200
        c.cookies.clear()
        c.cookies.set("starkey_session", carol_cookie)
        assert (await c.get("/api/v1/auth/me")).status_code == 401
        assert (await c.post("/api/v1/auth/login", json=LOGIN_CAROL)).status_code == 401

        # last-admin and self-delete guards, logout
        c.cookies.clear()
        c.cookies.set("starkey_session", admin_cookie)
        assert (await c.patch("/api/v1/auth/users/admin", json={"roles": ["user"]})).status_code == 409
        assert (await c.delete("/api/v1/auth/users/admin")).status_code == 409
        assert (await c.delete("/api/v1/auth/users/carol")).status_code == 204
        assert (await c.post("/api/v1/auth/logout")).status_code == 200
        c.cookies.set("starkey_session", admin_cookie)
        assert (await c.get("/api/v1/auth/me")).status_code == 401


@pytest.mark.pg_features("auth")
async def test_expired_session_is_401(pg_db, monkeypatch):
    monkeypatch.setenv("STARKEY_ADMIN_PASSWORD", "bootstrap-pw")
    async with app_client(["auth"], ctx=_ctx(pg_db), run_migrations=False) as c:
        await c.post("/api/v1/auth/login", json={"user": "admin", "password": "bootstrap-pw"})
        await pg_db.execute("UPDATE auth_sessions SET expires_at = now() - interval '1 minute'")
        assert (await c.get("/api/v1/auth/me")).status_code == 401
