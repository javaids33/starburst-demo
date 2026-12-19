"""Reads the live catalog through core.trino (information_schema only; nothing is changed)."""

from __future__ import annotations

from typing import Any

from console_api.core.sqlsafe import quote_ident, sql_literal
from console_api.core.tags import console_tags, source_for

from .catalog import Catalog

FEATURE_ID = "releases"
READ_TIMEOUT_S = 60.0
SKIP_SCHEMAS = ("information_schema",)


class LiveError(RuntimeError):
    pass


async def run_sql(ctx: Any, sql: str, user: str | None = None, timeout_s: float = READ_TIMEOUT_S) -> list[list[Any]]:
    if ctx.trino is None:
        raise LiveError("Trino is unavailable")
    res = await ctx.trino.execute(
        sql, user=user, source=source_for(FEATURE_ID), client_tags=console_tags(FEATURE_ID), timeout_s=timeout_s
    )
    if res.error is not None:
        raise LiveError(res.error.message)
    return list(res.rows)


async def list_schemas(ctx: Any, catalog: str, user: str | None = None) -> list[str]:
    rows = await run_sql(ctx, f"SELECT schema_name FROM {quote_ident(catalog)}.information_schema.schemata", user)
    return sorted(str(r[0]) for r in rows if str(r[0]) not in SKIP_SCHEMAS)


async def live_catalog(
    ctx: Any, catalog: str, schemas: list[str] | None = None, user: str | None = None
) -> Catalog:
    """Tables (with columns), views and materialized views of `schemas` (all schemas when None).
    Schemas that do not exist are simply absent from the result."""
    cat = Catalog(catalog.lower())
    cq = quote_ident(catalog)
    if schemas is None:
        schemas = await list_schemas(ctx, catalog, user)
    schemas = sorted({s.lower() for s in schemas})
    if not schemas:
        return cat
    inlist = ", ".join(sql_literal(s) for s in schemas)
    for (s,) in await run_sql(
        ctx, f"SELECT schema_name FROM {cq}.information_schema.schemata WHERE schema_name IN ({inlist})", user
    ):
        cat.schema(str(s))
    if not cat.schemas:
        return cat
    inlist = ", ".join(sql_literal(s) for s in cat.schemas)
    view_names: set[tuple[str, str]] = set()
    for s, t, ty in await run_sql(
        ctx,
        f"SELECT table_schema, table_name, table_type FROM {cq}.information_schema.tables "
        f"WHERE table_schema IN ({inlist})",
        user,
    ):
        if str(ty).upper() == "VIEW":
            view_names.add((str(s), str(t)))
        else:
            cat.schema(str(s)).tables[str(t)] = []
    for s, t, c, ty in await run_sql(
        ctx,
        f"SELECT table_schema, table_name, column_name, data_type FROM {cq}.information_schema.columns "
        f"WHERE table_schema IN ({inlist}) ORDER BY table_schema, table_name, ordinal_position",
        user,
    ):
        sch = cat.schema(str(s))
        if str(t) in sch.tables:
            sch.tables[str(t)].append((str(c).lower(), str(ty).lower()))
    for s, t, d in await run_sql(
        ctx,
        f"SELECT table_schema, table_name, view_definition FROM {cq}.information_schema.views "
        f"WHERE table_schema IN ({inlist})",
        user,
    ):
        if (str(s), str(t)) in view_names:
            cat.schema(str(s)).views[str(t)] = str(d or "").strip()
    try:
        for s, t, d in await run_sql(
            ctx,
            "SELECT schema_name, name, definition FROM system.metadata.materialized_views "
            f"WHERE catalog_name = {sql_literal(catalog)} AND schema_name IN ({inlist})",
            user,
        ):
            cat.schema(str(s)).mvs[str(t)] = str(d or "").strip()
            cat.schema(str(s)).tables.pop(str(t), None)
    except LiveError:
        pass  # connector without native materialized views
    return cat
