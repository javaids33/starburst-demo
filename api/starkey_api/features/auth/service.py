"""Auth service: user store, sessions, bootstrap and the registry 'session' authn resolver."""

from __future__ import annotations

import asyncio
import os
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, Request

from starkey_api.core.deps import User

from .passwords import hash_password, verify_password

COOKIE = "starkey_session"
VALID_ROLES = ("admin", "user")
DEFAULT_TTL_HOURS = 12.0
# Used to burn the same CPU for unknown users so login timing does not reveal which users exist.
_DUMMY_HASH = hash_password("starkey-dummy-password")


def ttl_hours() -> float:
    try:
        return float(os.environ.get("STARKEY_SESSION_TTL_HOURS", DEFAULT_TTL_HOURS))
    except ValueError:
        return DEFAULT_TTL_HOURS


class AuthService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    @property
    def db(self) -> Any:
        return self.ctx.db

    # ---- users
    async def list_users(self) -> list[dict[str, Any]]:
        return await self.db.fetch(
            "SELECT user_name, roles, disabled, created_at FROM auth_users ORDER BY user_name"
        )

    async def get_user(self, name: str) -> dict[str, Any] | None:
        return await self.db.fetchrow(
            "SELECT user_name, roles, disabled, created_at FROM auth_users WHERE user_name = %s", name
        )

    async def create_user(self, name: str, password: str, roles: list[str]) -> bool:
        h = await asyncio.to_thread(hash_password, password)
        n = await self.db.execute(
            "INSERT INTO auth_users (user_name, password_hash, roles) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_name) DO NOTHING",
            name, h, roles,
        )
        return bool(n)

    async def update_user(self, name: str, *, password: str | None, roles: list[str] | None,
                          disabled: bool | None) -> None:
        if password is not None:
            h = await asyncio.to_thread(hash_password, password)
            await self.db.execute("UPDATE auth_users SET password_hash = %s WHERE user_name = %s", h, name)
        if roles is not None:
            await self.db.execute("UPDATE auth_users SET roles = %s WHERE user_name = %s", roles, name)
        if disabled is not None:
            await self.db.execute("UPDATE auth_users SET disabled = %s WHERE user_name = %s", disabled, name)
        if password is not None or disabled:
            await self.db.execute("DELETE FROM auth_sessions WHERE user_name = %s", name)

    async def delete_user(self, name: str) -> bool:
        await self.db.execute("DELETE FROM auth_sessions WHERE user_name = %s", name)
        return bool(await self.db.execute("DELETE FROM auth_users WHERE user_name = %s", name))

    async def active_admin_count(self, excluding: str | None = None) -> int:
        n = await self.db.fetchval(
            "SELECT count(*) FROM auth_users WHERE 'admin' = ANY(roles) AND NOT disabled "
            "AND user_name <> COALESCE(%s, '')",
            excluding,
        )
        return int(n or 0)

    # ---- sessions
    async def login(self, name: str, password: str) -> tuple[str, datetime, dict[str, Any]] | None:
        row = await self.db.fetchrow(
            "SELECT user_name, password_hash, roles, disabled FROM auth_users WHERE user_name = %s", name
        )
        ok = await asyncio.to_thread(verify_password, password, row["password_hash"] if row else _DUMMY_HASH)
        if not row or not ok or row["disabled"]:
            return None
        sid = secrets.token_urlsafe(32)
        expires = datetime.now(UTC) + timedelta(hours=ttl_hours())
        await self.db.execute(
            "INSERT INTO auth_sessions (id, user_name, expires_at) VALUES (%s, %s, %s)", sid, name, expires
        )
        await self.db.execute("DELETE FROM auth_sessions WHERE expires_at < now()")
        return sid, expires, {"user_name": row["user_name"], "roles": list(row["roles"] or [])}

    async def logout(self, sid: str) -> None:
        await self.db.execute("DELETE FROM auth_sessions WHERE id = %s", sid)

    async def user_for_session(self, sid: str) -> User | None:
        row = await self.db.fetchrow(
            "SELECT u.user_name, u.roles FROM auth_sessions s JOIN auth_users u ON u.user_name = s.user_name "
            "WHERE s.id = %s AND s.expires_at > now() AND NOT u.disabled",
            sid,
        )
        return User(row["user_name"], row["roles"] or ()) if row else None

    async def resolve(self, request: Request) -> User:
        """The registry authn 'session' resolver: cookie -> user, else 401."""
        sid = request.cookies.get(COOKIE)
        user = await self.user_for_session(sid) if sid else None
        if user is None:
            raise HTTPException(401, "not authenticated")
        return user

    # ---- bootstrap
    async def bootstrap(self) -> None:
        """Create 'admin' when there are no users (session mode, or STARKEY_ADMIN_PASSWORD set)."""
        env_pw = os.environ.get("STARKEY_ADMIN_PASSWORD")
        if self.ctx.settings.auth_mode != "session" and not env_pw:
            return
        if await self.db.fetchval("SELECT count(*) FROM auth_users"):
            return
        pw = env_pw or secrets.token_urlsafe(12)
        if await self.create_user("admin", pw, ["admin"]) and not env_pw:
            self.ctx.log.warning("auth: created user 'admin' with generated password: %s (shown once)", pw)
