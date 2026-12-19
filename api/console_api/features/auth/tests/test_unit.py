"""Unit tests: hashing, 401/403 behaviour in session mode, header mode unchanged (FakeDb)."""

import pytest

from console_api.features.auth.passwords import hash_password, verify_password
from console_api.testing.db import FakeDb, app_client


def test_scrypt_roundtrip():
    h = hash_password("s3cret-pass", n=2**10)
    assert h.startswith("scrypt$") and "s3cret" not in h
    assert verify_password("s3cret-pass", h)
    assert not verify_password("wrong", h)
    assert not verify_password("x", "garbage")


async def test_header_mode_unchanged():
    async with app_client(["auth"], db=FakeDb(), user="alice") as c:
        r = await c.get("/api/v1/auth/me")
        assert r.status_code == 200
        assert r.json()["user"] == "alice" and r.json()["auth_mode"] == "header"
        assert (await c.get("/api/v1/auth/users")).status_code == 403


async def test_session_mode_no_cookie_is_401_and_header_ignored():
    async with app_client(["auth"], db=FakeDb(), user="admin", auth_mode="session") as c:
        assert (await c.get("/api/v1/auth/me")).status_code == 401
        assert (await c.get("/api/v1/auth/users")).status_code == 401
        c.cookies.set("console_session", "bogus")
        assert (await c.get("/api/v1/auth/me")).status_code == 401


async def test_session_mode_cookie_resolves_user_and_roles():
    db = FakeDb().when(
        r"FROM auth_sessions s JOIN auth_users", [{"user_name": "bob", "roles": ["user"]}]
    )
    async with app_client(["auth"], db=db, auth_mode="session", admins="nobody") as c:
        c.cookies.set("console_session", "tok")
        r = await c.get("/api/v1/auth/me")
        assert r.status_code == 200 and r.json()["user"] == "bob" and r.json()["is_admin"] is False
        assert (await c.get("/api/v1/auth/users")).status_code == 403


async def test_login_rejects_bad_credentials():
    async with app_client(["auth"], db=FakeDb(), auth_mode="session") as c:
        r = await c.post("/api/v1/auth/login", json={"user": "nobody", "password": "x"})
        assert r.status_code == 401
        assert "set-cookie" not in r.headers


BAD_USERS = [
    {"user_name": "a b", "password": "longenough"},
    {"user_name": "ab", "password": "short"},
    {"user_name": "ab", "password": "longenough", "roles": ["root"]},
]


@pytest.mark.parametrize("body", BAD_USERS)
async def test_user_validation(body):
    async with app_client(["auth"], db=FakeDb(), user="admin") as c:
        assert (await c.post("/api/v1/auth/users", json=body)).status_code == 422
