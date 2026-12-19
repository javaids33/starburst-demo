"""FastAPI dependencies: ctx, identity, admin guard.

    @router.post("/things")
    async def create(body: Body, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)): ...

    @router.delete("/things/{id}", dependencies=[Depends(require_admin)])

auth_mode=header : user = header X-Console-User, else 'anonymous' (dev).
auth_mode=session: user = registry authn 'session' resolver(request) (provided by the `auth` feature), which
                   returns the user or raises 401. X-Console-User is ignored.
"""

from __future__ import annotations

import inspect
from typing import Any

from fastapi import Depends, HTTPException, Request

from .context import Ctx
from .settings import Settings, get_settings

USER_HEADER = "X-Console-User"
ANONYMOUS = "anonymous"


class User(str):
    """A user name (behaves as `str`) that may carry roles from the authn resolver."""

    roles: tuple[str, ...]

    def __new__(cls, name: str, roles: Any = ()) -> User:
        obj = super().__new__(cls, name)
        obj.roles = tuple(roles or ())
        return obj

    @property
    def name(self) -> str:
        return str(self)


def get_ctx(request: Request) -> Ctx:
    ctx = getattr(request.app.state, "ctx", None)
    if ctx is None:
        raise HTTPException(503, "console is starting up")
    return ctx


def _settings_of(request: Request) -> Settings:
    ctx = getattr(request.app.state, "ctx", None)
    return ctx.settings if ctx is not None else get_settings()


def _to_user(obj: Any) -> User:
    if isinstance(obj, User):
        return obj
    if isinstance(obj, str):
        return User(obj)
    if isinstance(obj, dict):
        name = obj.get("user") or obj.get("user_name") or obj.get("name")
        if not name:
            raise HTTPException(401, "not authenticated")
        return User(str(name), obj.get("roles") or ())
    name = getattr(obj, "user", None) or getattr(obj, "user_name", None) or getattr(obj, "name", None)
    if not name:
        raise HTTPException(401, "not authenticated")
    return User(str(name), getattr(obj, "roles", ()) or ())


async def current_user(request: Request) -> User:
    cached = getattr(request.state, "console_user", None)
    if cached is not None:
        return cached
    settings = _settings_of(request)
    if settings.auth_mode == "session":
        ctx = getattr(request.app.state, "ctx", None)
        resolver = ctx.registry.get("authn", "session") if ctx is not None else None
        if resolver is None:
            raise HTTPException(503, "auth_mode=session but no session authenticator is installed (feature 'auth')")
        res = resolver(request)
        if inspect.isawaitable(res):
            res = await res
        if res is None:
            raise HTTPException(401, "not authenticated")
        user = _to_user(res)
    else:
        name = (request.headers.get(USER_HEADER) or "").strip()
        user = User(name or ANONYMOUS)
    request.state.console_user = user
    return user


def is_admin(user: Any, settings: Settings | None = None) -> bool:
    """True when the user is listed in CONSOLE_ADMINS or carries the 'admin' role (session auth)."""
    if not user:
        return False
    settings = settings or get_settings()
    if str(user) in settings.admins_list:
        return True
    return "admin" in (getattr(user, "roles", None) or ())


async def require_admin(request: Request, user: User = Depends(current_user)) -> User:
    if not is_admin(user, _settings_of(request)):
        raise HTTPException(403, "admin only")
    return user


def effective_run_as(user: Any, requested: str | None, settings: Settings | None = None) -> str:
    """Admins may act as `requested`; everyone else always runs as themselves."""
    if requested and is_admin(user, settings):
        return requested
    return str(user)
