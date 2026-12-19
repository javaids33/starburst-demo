from __future__ import annotations

import re
import time
from typing import Any

import sqlglot
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlglot import exp

from console_api.core.comments import merge_tail, split_tail, strip_tail
from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin
from console_api.core.sqlsafe import qualified, quote_ident, sql_literal, validate_ident
from console_api.core.tags import console_tags

from . import objects as objs

FEATURE_ID = "catalog_explorer"
USER_SOURCE = "console-catalog_explorer"
INTERNAL_SOURCE = "console-internal"
CACHE_TTL_S = 30.0

router = APIRouter(tags=["catalog_explorer"])

MAINTENANCE_ACTIONS = ("optimize", "expire_snapshots", "remove_orphan_files", "drop_extended_stats", "analyze")
_RETENTION_RE = re.compile(r"^\d+(\.\d+)?(ns|us|ms|s|m|h|d)$")

_cache: dict[tuple, tuple[float, Any]] = {}


def clear_cache() -> None:
    _cache.clear()


def _ident(*names: str) -> None:
    try:
        for n in names:
            validate_ident(n)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


def _err(error: Any) -> dict[str, Any] | None:
    if error is None:
        return None
    return {
        "message": error.message,
        "error_name": error.error_name,
        "error_type": error.error_type,
        "line": error.line,
        "column": error.column,
    }


async def _read(ctx: Ctx, sql: str, user: str):
    """Metadata read (crawl-style: source console-internal), run as the caller."""
    res = await ctx.trino.execute(
        sql, user=str(user), source=INTERNAL_SOURCE, client_tags=console_tags("internal")
    )
    if res.error:
        raise HTTPException(502, res.error.message)
    return res


async def _act(ctx: Ctx, sql: str, user: str):
    return await ctx.trino.execute(
        sql, user=str(user), source=USER_SOURCE, client_tags=console_tags(FEATURE_ID)
    )


def _confirm(given: str | None, expected: str) -> None:
    if given != expected:
        raise HTTPException(400, f"confirm must equal the object name {expected!r}")


# --------------------------------------------------------------------------- tree


async def _list_tables(ctx: Ctx, catalog: str, schema: str, user: str) -> dict[str, Any]:
    """All tables/views of a schema as {tables:[{name,type}]}, shared by /tree and /objects (30s cache)."""
    key = (str(user), catalog, schema)
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1]
    _ident(catalog, schema)
    res = await _read(
        ctx,
        f"SELECT table_name, table_type FROM {quote_ident(catalog)}.information_schema.tables "
        f"WHERE table_schema = {sql_literal(schema)} ORDER BY 1",
        user,
    )
    out = {"tables": [{"name": r[0], "type": "VIEW" if "VIEW" in str(r[1]).upper() else "TABLE"} for r in res.rows]}
    _cache[key] = (time.monotonic(), out)
    return out


@router.get("/tree")
async def tree(
    catalog: str | None = None,
    schema: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    q: str | None = None,
    meta: bool = False,
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
):
    """Tree levels. At schema level `limit`/`offset`/`q` page the tables lazily: {tables, total}; `meta=true`
    adds certified/tier/pii/heat to each returned table."""
    if schema and not catalog:
        raise HTTPException(400, "schema requires catalog")
    if catalog and schema:
        out = await _list_tables(ctx, catalog, schema, user)
        if limit is None and not q:
            return out
        names = [t for t in out["tables"] if not q or q.lower() in t["name"].lower()]
        page = names[offset : offset + (limit or len(names))]
        if meta and page:
            rows, _ = await objs.enrich(ctx.db, catalog, schema, page)
            page = [
                {"name": r["name"], "type": r["type"], "certified": r["certified"], "tier": r["tier"],
                 "pii": r["pii"], "heat": r["heat"]}
                for r in rows
            ]
        return {"tables": page, "total": len(names)}
    key = (str(user), catalog, schema)
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1]
    if not catalog:
        res = await _read(ctx, "SELECT catalog_name, connector_name FROM system.metadata.catalogs ORDER BY 1", user)
        out: dict[str, Any] = {"catalogs": [{"name": r[0], "connector": r[1]} for r in res.rows]}
    else:
        _ident(catalog)
        res = await _read(
            ctx, f"SELECT schema_name FROM {quote_ident(catalog)}.information_schema.schemata ORDER BY 1", user
        )
        out = {"schemas": [r[0] for r in res.rows]}
    _cache[key] = (time.monotonic(), out)
    return out


@router.get("/objects")
async def objects(
    catalog: str,
    schema: str,
    q: str | None = None,
    kind: str | None = Query(default=None, pattern="^(?i:table|view)$"),
    certified: bool | None = None,
    pii: bool | None = None,
    tier: str | None = None,
    heat: str | None = None,
    owner: str | None = None,
    sort: str = Query(default="name"),
    order: str = Query(default="asc", pattern="^(asc|desc)$"),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
):
    """The objects of one schema with owner, certified/tier/PII tags, last updated, reads 30d, heat and health,
    filtered, sorted and paged server-side. `facets` count the filtered-by-name set, `total` the matches."""
    if sort not in objs.SORTS:
        raise HTTPException(400, f"sort must be one of {', '.join(objs.SORTS)}")
    tables = (await _list_tables(ctx, catalog, schema, user))["tables"]
    rows, sources = await objs.enrich(ctx.db, catalog, schema, tables)
    hits = objs.filter_rows(rows, q=q, kind=kind, certified=certified, pii=pii, tier=tier, heat=heat, owner=owner)
    hits = objs.sort_rows(hits, sort, order)
    return {
        "items": hits[offset : offset + limit],
        "total": len(hits),
        "all": len(rows),
        "facets": objs.facets(rows),
        "sources": sources,
    }


# --------------------------------------------------------------------------- table detail


async def _table_type(ctx: Ctx, c: str, s: str, t: str, user: str) -> str:
    res = await _read(
        ctx,
        f"SELECT table_type FROM {quote_ident(c)}.information_schema.tables "
        f"WHERE table_schema = {sql_literal(s)} AND table_name = {sql_literal(t)}",
        user,
    )
    if not res.rows:
        raise HTTPException(404, f"{c}.{s}.{t} not found")
    return "VIEW" if "VIEW" in str(res.rows[0][0]).upper() else "TABLE"


async def _table_comment(ctx: Ctx, c: str, s: str, t: str, user: str) -> str | None:
    res = await _read(
        ctx,
        "SELECT comment FROM system.metadata.table_comments "
        f"WHERE catalog_name = {sql_literal(c)} AND schema_name = {sql_literal(s)} AND table_name = {sql_literal(t)}",
        user,
    )
    return res.rows[0][0] if res.rows else None


def _visible(comment: str | None) -> str | None:
    """Human text only: the `[console:...]` machine tail is never shown to clients."""
    if comment is None:
        return None
    return strip_tail(comment) or None


async def _columns(ctx: Ctx, c: str, s: str, t: str, user: str) -> list[dict[str, Any]]:
    res = await _read(
        ctx,
        "SELECT column_name, data_type, is_nullable, comment "
        f"FROM {quote_ident(c)}.information_schema.columns "
        f"WHERE table_schema = {sql_literal(s)} AND table_name = {sql_literal(t)} ORDER BY ordinal_position",
        user,
    )
    return [
        {"name": r[0], "type": r[1], "nullable": str(r[2]).upper() != "NO", "comment": r[3]} for r in res.rows
    ]


@router.get("/table/{c}/{s}/{t}")
async def table_detail(c: str, s: str, t: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)):
    _ident(c, s, t)
    ttype = await _table_type(ctx, c, s, t, user)
    conn = await _read(
        ctx, f"SELECT connector_name FROM system.metadata.catalogs WHERE catalog_name = {sql_literal(c)}", user
    )
    connector = conn.rows[0][0] if conn.rows else None
    comment = await _table_comment(ctx, c, s, t, user)
    columns = await _columns(ctx, c, s, t, user)
    kind = "VIEW" if ttype == "VIEW" else "TABLE"
    ddl_res = await ctx.trino.execute(
        f"SHOW CREATE {kind} {qualified(c, s, t)}",
        user=str(user), source=INTERNAL_SOURCE, client_tags=console_tags("internal"),
    )
    ddl = ddl_res.rows[0][0] if ddl_res.rows and not ddl_res.error else None
    meta: dict[str, Any] | None = None
    try:
        rows, _ = await objs.enrich(ctx.db, c, s, [{"name": t, "type": ttype}])
        meta = {k: v for k, v in rows[0].items() if k not in ("name", "type", "fqn")}
    except Exception:  # governance/usage joins are optional
        ctx.log.info("catalog_explorer: metadata join failed for %s.%s.%s", c, s, t)
    return {
        "type": ttype,
        "connector": connector,
        "meta": meta,
        "comment": _visible(comment),
        # the machine tail is hidden from "comment"; its last_refreshed stamp (managed MVs) is surfaced here
        "last_refreshed": split_tail(comment)[1].get("last_refreshed") if comment else None,
        "columns": [{**c, "comment": _visible(c["comment"])} for c in columns],
        "ddl": ddl,
        "is_iceberg": connector in ("iceberg", "lakehouse"),
    }


# --------------------------------------------------------------------------- comments


class CommentBody(BaseModel):
    comment: str | None = ""


def _new_comment(current: str | None, new_text: str | None) -> str | None:
    """New human text with the existing `[console:...]` tail preserved."""
    _, tail = split_tail(current)
    merged = merge_tail(strip_tail(new_text or ""), tail)
    return merged or None


def _comment_sql(target: str, value: str | None) -> str:
    return f"COMMENT ON {target} IS {sql_literal(value) if value is not None else 'NULL'}"


@router.put("/table/{c}/{s}/{t}/comment")
async def put_table_comment(
    c: str, s: str, t: str, body: CommentBody, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
):
    _ident(c, s, t)
    ttype = await _table_type(ctx, c, s, t, user)
    current = await _table_comment(ctx, c, s, t, user)
    new = _new_comment(current, body.comment)
    res = await _act(ctx, _comment_sql(f"{ttype} {qualified(c, s, t)}", new), user)
    if res.error:
        raise HTTPException(400, res.error.message)
    clear_cache()
    return {"comment": new}


@router.put("/table/{c}/{s}/{t}/columns/{col}/comment")
async def put_column_comment(
    c: str, s: str, t: str, col: str, body: CommentBody,
    ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user),
):
    _ident(c, s, t, col)
    await _table_type(ctx, c, s, t, user)
    cols = {x["name"]: x for x in await _columns(ctx, c, s, t, user)}
    if col not in cols:
        raise HTTPException(404, f"column {col!r} not found")
    new = _new_comment(cols[col]["comment"], body.comment)
    res = await _act(ctx, _comment_sql(f"COLUMN {qualified(c, s, t)}.{quote_ident(col)}", new), user)
    if res.error:
        raise HTTPException(400, res.error.message)
    return {"comment": new}


# --------------------------------------------------------------------------- maintenance


class MaintenanceBody(BaseModel):
    catalog: str
    schema_: str = Field(alias="schema")
    table: str
    action: str
    params: dict[str, Any] = Field(default_factory=dict)

    model_config = {"populate_by_name": True}


def _maintenance_sql(body: MaintenanceBody) -> str:
    if body.action not in MAINTENANCE_ACTIONS:
        raise HTTPException(400, f"action must be one of {', '.join(MAINTENANCE_ACTIONS)}")
    _ident(body.catalog, body.schema_, body.table)
    target = qualified(body.catalog, body.schema_, body.table)
    if body.action == "analyze":
        return f"ANALYZE {target}"
    if body.action in ("optimize", "drop_extended_stats"):
        return f"ALTER TABLE {target} EXECUTE {body.action}"
    retention = str(body.params.get("retention_threshold") or "7d")
    if not _RETENTION_RE.match(retention):
        raise HTTPException(400, f"invalid retention_threshold {retention!r}")
    return f"ALTER TABLE {target} EXECUTE {body.action}(retention_threshold => {sql_literal(retention)})"


@router.post("/maintenance")
async def maintenance(body: MaintenanceBody, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)):
    sql = _maintenance_sql(body)
    res = await _act(ctx, sql, user)
    return {
        "sql": sql,
        "columns": [{"name": c.name, "type": c.type} for c in res.columns],
        "rows": res.rows,
        "error": _err(res.error),
    }


# --------------------------------------------------------------------------- guarded DDL


class SchemaBody(BaseModel):
    catalog: str
    schema_: str = Field(alias="schema")
    confirm: str | None = None

    model_config = {"populate_by_name": True}


class RenameBody(BaseModel):
    new_name: str
    confirm: str | None = None


class CtasBody(BaseModel):
    catalog: str
    schema_: str = Field(alias="schema")
    table: str
    sql: str
    confirm: str | None = None

    model_config = {"populate_by_name": True}


async def _ddl(ctx: Ctx, sql: str, user: str, status: int = 409) -> dict[str, Any]:
    res = await _act(ctx, sql, user)
    if res.error:
        raise HTTPException(status, res.error.message)
    clear_cache()
    return {"sql": sql, "ok": True}


@router.post("/schemas", dependencies=[Depends(require_admin)])
async def create_schema(body: SchemaBody, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)):
    _ident(body.catalog, body.schema_)
    if body.confirm is not None:
        _confirm(body.confirm, body.schema_)
    return await _ddl(ctx, f"CREATE SCHEMA {quote_ident(body.catalog)}.{quote_ident(body.schema_)}", user)


@router.delete("/schemas/{c}/{s}", dependencies=[Depends(require_admin)])
async def drop_schema(
    c: str, s: str, confirm: str | None = Query(default=None),
    ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user),
):
    _ident(c, s)
    _confirm(confirm, s)
    return await _ddl(ctx, f"DROP SCHEMA {quote_ident(c)}.{quote_ident(s)}", user)


@router.delete("/table/{c}/{s}/{t}", dependencies=[Depends(require_admin)])
async def drop_table(
    c: str, s: str, t: str, confirm: str | None = Query(default=None),
    ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user),
):
    _ident(c, s, t)
    _confirm(confirm, t)
    ttype = await _table_type(ctx, c, s, t, user)
    return await _ddl(ctx, f"DROP {ttype} {qualified(c, s, t)}", user)


@router.post("/table/{c}/{s}/{t}/rename", dependencies=[Depends(require_admin)])
async def rename_table(
    c: str, s: str, t: str, body: RenameBody, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
):
    _ident(c, s, t, body.new_name)
    _confirm(body.confirm, t)
    ttype = await _table_type(ctx, c, s, t, user)
    sql = f"ALTER {ttype} {qualified(c, s, t)} RENAME TO {qualified(c, s, body.new_name)}"
    return await _ddl(ctx, sql, user)


def _validate_select(sql: str) -> str:
    try:
        stmts = [e for e in sqlglot.parse(sql, read="trino") if e is not None]
    except sqlglot.errors.SqlglotError as e:
        raise HTTPException(400, f"invalid SQL: {e}") from None
    if len(stmts) != 1:
        raise HTTPException(400, "exactly one SELECT statement is required")
    node = stmts[0]
    if not isinstance(node, (exp.Select, exp.Union, exp.Subquery)):
        raise HTTPException(400, "only a SELECT statement is allowed")
    return node.sql(dialect="trino")


@router.post("/ctas", dependencies=[Depends(require_admin)])
async def ctas(body: CtasBody, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)):
    _ident(body.catalog, body.schema_, body.table)
    if body.confirm is not None:
        _confirm(body.confirm, body.table)
    select_sql = _validate_select(body.sql)
    return await _ddl(ctx, f"CREATE TABLE {qualified(body.catalog, body.schema_, body.table)} AS {select_sql}", user)
