"""/api/v1/auth: login, logout, me, and admin user CRUD."""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator

from starkey_api.core.context import Ctx
from starkey_api.core.deps import current_user, get_ctx, is_admin, require_admin

from .service import COOKIE, VALID_ROLES, AuthService, ttl_hours

router = APIRouter(tags=["auth"])

NAME_RE = re.compile(r"^[A-Za-z0-9_.@-]{1,100}$")


def svc(ctx: Ctx = Depends(get_ctx)) -> AuthService:
    return AuthService(ctx)


def _roles(v: list[str] | None) -> list[str] | None:
    if v is None:
        return None
    bad = [r for r in v if r not in VALID_ROLES]
    if bad:
        raise ValueError(f"unknown roles {bad}; expected {list(VALID_ROLES)}")
    return sorted(set(v))


class LoginIn(BaseModel):
    user: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=1000)


class UserIn(BaseModel):
    user_name: str
    password: str = Field(min_length=8, max_length=1000)
    roles: list[str] = Field(default_factory=lambda: ["user"])

    @field_validator("user_name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError("user_name must be 1-100 chars of letters, digits, _ . @ -")
        return v

    @field_validator("roles")
    @classmethod
    def _r(cls, v: list[str]) -> list[str]:
        return _roles(v) or ["user"]


class UserPatch(BaseModel):
    password: str | None = Field(default=None, min_length=8, max_length=1000)
    roles: list[str] | None = None
    disabled: bool | None = None

    @field_validator("roles")
    @classmethod
    def _r(cls, v: list[str] | None) -> list[str] | None:
        return _roles(v)


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "user_name": row["user_name"], "roles": list(row.get("roles") or []),
        "disabled": bool(row.get("disabled")), "created_at": row.get("created_at"),
    }


@router.post("/login")
@router.post("/login/", include_in_schema=False)
async def login(body: LoginIn, response: Response, s: AuthService = Depends(svc)):
    res = await s.login(body.user, body.password)
    if res is None:
        raise HTTPException(401, "invalid user or password")
    sid, expires, user = res
    response.set_cookie(
        COOKIE, sid, httponly=True, samesite="lax", path="/", expires=expires,
        max_age=int(ttl_hours() * 3600),
    )
    return {"user": user["user_name"], "roles": user["roles"], "auth_mode": s.ctx.settings.auth_mode}


@router.post("/logout")
@router.post("/logout/", include_in_schema=False)
async def logout(request: Request, response: Response, s: AuthService = Depends(svc)):
    sid = request.cookies.get(COOKIE)
    if sid:
        await s.logout(sid)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
@router.get("/me/", include_in_schema=False)
async def me(ctx: Ctx = Depends(get_ctx), user=Depends(current_user)):
    roles = list(getattr(user, "roles", ()) or ())
    return {
        "user": str(user), "roles": roles, "auth_mode": ctx.settings.auth_mode,
        "is_admin": is_admin(user, ctx.settings),
    }


@router.get("/users", dependencies=[Depends(require_admin)])
@router.get("/users/", include_in_schema=False, dependencies=[Depends(require_admin)])
async def list_users(s: AuthService = Depends(svc)):
    items = [_public(r) for r in await s.list_users()]
    return {"items": items, "total": len(items)}


@router.post("/users", status_code=201, dependencies=[Depends(require_admin)])
@router.post("/users/", status_code=201, include_in_schema=False, dependencies=[Depends(require_admin)])
async def create_user(body: UserIn, s: AuthService = Depends(svc)):
    if not await s.create_user(body.user_name, body.password, body.roles):
        raise HTTPException(409, f"user {body.user_name!r} already exists")
    row = await s.get_user(body.user_name)
    return _public(row or {"user_name": body.user_name, "roles": body.roles})


@router.patch("/users/{user_name}")
async def patch_user(user_name: str, body: UserPatch, s: AuthService = Depends(svc), admin=Depends(require_admin)):
    row = await s.get_user(user_name)
    if row is None:
        raise HTTPException(404, "no such user")
    demotes = (body.roles is not None and "admin" not in body.roles) or body.disabled
    if demotes and "admin" in (row["roles"] or []) and await s.active_admin_count(excluding=user_name) == 0:
        raise HTTPException(409, "cannot remove or disable the last active admin")
    await s.update_user(user_name, password=body.password, roles=body.roles, disabled=body.disabled)
    return _public(await s.get_user(user_name) or row)


@router.delete("/users/{user_name}", status_code=204)
async def delete_user(user_name: str, s: AuthService = Depends(svc), admin=Depends(require_admin)):
    row = await s.get_user(user_name)
    if row is None:
        raise HTTPException(404, "no such user")
    if str(admin) == user_name:
        raise HTTPException(409, "you cannot delete yourself")
    if "admin" in (row["roles"] or []) and await s.active_admin_count(excluding=user_name) == 0:
        raise HTTPException(409, "cannot delete the last active admin")
    await s.delete_user(user_name)
    return Response(status_code=204)
