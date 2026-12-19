"""HTTP API for the pod config builder: /api/v1/pod_config_builder/generate and /configs."""

from __future__ import annotations

from typing import Any, Literal

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from starkey_api.core.context import Ctx
from starkey_api.core.deps import current_user, get_ctx

from . import service
from .render import TableSpec, budget_warnings, memory_budget_bytes, render, sidecar_config

router = APIRouter(tags=["pod_config_builder"])

TENANT_RE = r"^[a-z][a-z0-9-]{0,62}$"
MAX_TABLES = 50
MAX_YAML_CHARS = 256 * 1024


class TableIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_name: str = Field(alias="schema", min_length=1, max_length=128)
    table: str = Field(min_length=1, max_length=128)
    alias: str | None = Field(default=None, max_length=128)
    columns: list[str] | None = Field(default=None, max_length=500)
    filter: str | None = Field(default=None, max_length=1000)


class GenerateIn(BaseModel):
    tenant: str = Field(pattern=TENANT_RE)
    tables: list[TableIn] = Field(min_length=1, max_length=MAX_TABLES)
    refresh_seconds: int = Field(default=3, ge=1, le=86400)
    format: Literal["yaml", "compose", "helm"] = "yaml"


class ConfigIn(BaseModel):
    tenant: str = Field(pattern=TENANT_RE)
    yaml: str = Field(min_length=1, max_length=MAX_YAML_CHARS)


def _row(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": r["id"],
        "tenant": r["tenant"],
        "yaml": r["yaml"],
        "created_by": r["created_by"],
        "created_at": r["created_at"],
    }


async def _validated_tables(ctx: Ctx, user: str, body: GenerateIn) -> list[TableSpec]:
    specs: list[TableSpec] = []
    seen_alias: set[str] = set()
    seen_table: dict[str, Any] = {}
    for t in body.tables:
        schema, table = service.normalise_table_name(t.schema_name, t.table)
        key = f"{schema}.{table}"
        if key not in seen_table:
            seen_table[key] = await service.load_table(ctx, user, schema, table)
        meta = seen_table[key]
        columns = service.check_columns(meta, t.columns) if t.columns else None
        alias = service.ident(t.alias, "alias") if t.alias else table
        if alias in seen_alias:
            raise HTTPException(422, f"duplicate alias {alias!r}")
        seen_alias.add(alias)
        specs.append(TableSpec(schema, table, alias, columns, service.validate_filter(t.filter)))
    return specs


@router.post("/generate")
async def generate(body: GenerateIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    specs = await _validated_tables(ctx, str(user), body)
    total = 0
    for t in specs:
        total += await service.table_bytes(ctx, str(user), t.schema, t.table)
    budget = memory_budget_bytes()
    cfg = sidecar_config(body.tenant, specs, body.refresh_seconds, ctx.settings)
    output = render(body.format, body.tenant, cfg, budget)
    return {
        "output": output,
        "size_estimate_bytes": total,
        "warnings": budget_warnings(total, budget, any(t.filter for t in specs)),
    }


@router.get("/configs")
async def list_configs(
    tenant: str | None = Query(default=None, max_length=63),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    where, args = "", []
    if tenant:
        where, args = "WHERE tenant = %s", [tenant]
    total = await ctx.db.fetchval(f"SELECT count(*) FROM pod_config_builder_configs {where}", *args)
    rows = await ctx.db.fetch(
        "SELECT id, tenant, yaml, created_by, created_at FROM pod_config_builder_configs "
        f"{where} ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        *args,
        limit,
        offset,
    )
    return {"items": [_row(r) for r in rows], "total": int(total or 0)}


@router.post("/configs", status_code=201)
async def save_config(body: ConfigIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    try:
        parsed = yaml.safe_load(body.yaml)
    except yaml.YAMLError as e:
        raise HTTPException(422, f"config is not valid YAML: {e}") from None
    if not isinstance(parsed, dict):
        raise HTTPException(422, "config must be a YAML mapping")
    if parsed.get("tenant") != body.tenant:
        raise HTTPException(422, f"config 'tenant' must equal {body.tenant!r}")
    row = await ctx.db.fetchrow(
        "INSERT INTO pod_config_builder_configs (tenant, yaml, created_by) VALUES (%s, %s, %s) "
        "RETURNING id, tenant, yaml, created_by, created_at",
        body.tenant,
        body.yaml,
        str(user),
    )
    return _row(row or {})


router.add_api_route("/configs/", list_configs, methods=["GET"], include_in_schema=False)
router.add_api_route("/configs/", save_config, methods=["POST"], status_code=201, include_in_schema=False)
