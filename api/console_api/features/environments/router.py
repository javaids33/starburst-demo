"""HTTP API for environments: /api/v1/environments/... (reads open, writes admin-only).

Bodies are strict: unknown fields (for example a plaintext `token`) are rejected with 422.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx, require_admin

from .service import EnvError, EnvironmentsService

router = APIRouter(tags=["environments"])

NAME_RE = r"^[a-z][a-z0-9_-]{0,39}$"
TOKEN_ENV_RE = r"^[A-Z_][A-Z0-9_]{0,99}$"
COLOR_RE = r"^#[0-9a-fA-F]{6}$"
KindT = Literal["dev", "uat", "prod"]


def _check_url(v: str | None) -> str | None:
    if v is None:
        return v
    p = urlparse(v)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("must be an http(s) URL with a host")
    return v.rstrip("/")


class EnvIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=NAME_RE)
    kind: KindT
    trino_url: str = Field(min_length=1, max_length=500)
    api_url: str | None = Field(default=None, max_length=500)
    token_env: str | None = Field(default=None, pattern=TOKEN_ENV_RE, description="name of an env var, not a value")
    air_gapped: bool = False
    color: str | None = Field(default=None, pattern=COLOR_RE)

    @field_validator("trino_url", "api_url")
    @classmethod
    def _valid_url(cls, v: str | None) -> str | None:
        return _check_url(v)


class EnvPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: KindT | None = None
    trino_url: str | None = Field(default=None, min_length=1, max_length=500)
    api_url: str | None = Field(default=None, max_length=500)
    token_env: str | None = Field(default=None, pattern=TOKEN_ENV_RE, description="name of an env var, not a value")
    air_gapped: bool | None = None
    color: str | None = Field(default=None, pattern=COLOR_RE)

    @field_validator("trino_url", "api_url")
    @classmethod
    def _valid_url(cls, v: str | None) -> str | None:
        return _check_url(v)


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except EnvError as e:
        raise HTTPException(e.status, str(e)) from e


def _service(ctx: Ctx) -> EnvironmentsService:
    return EnvironmentsService(ctx)


def _page(items: list[Any]) -> dict[str, Any]:
    return {"items": items, "total": len(items)}


@router.get("/envs")
async def list_envs(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return _page(await _service(ctx).list())


@router.post("/envs", status_code=201, dependencies=[Depends(require_admin)])
async def create_env(body: EnvIn, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    with _errors():
        return await _service(ctx).create(body.model_dump())


@router.get("/envs/{name}")
async def get_env(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    with _errors():
        return await _service(ctx).must_get(name)


@router.patch("/envs/{name}", dependencies=[Depends(require_admin)])
async def update_env(name: str, body: EnvPatch, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    with _errors():
        return await _service(ctx).update(name, body.model_dump(exclude_unset=True))


@router.delete("/envs/{name}", dependencies=[Depends(require_admin)])
async def delete_env(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    with _errors():
        await _service(ctx).delete(name)
    return {"deleted": name}


@router.post("/envs/{name}/ping")
async def ping_env(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    with _errors():
        return await _service(ctx).ping(name)


@router.get("/current")
async def current_env(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    row = await _service(ctx).current()
    if row is None:
        raise HTTPException(404, "no local environment is registered")
    return row
