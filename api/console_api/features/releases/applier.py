# ruff: noqa: E501
"""Trino side of apply and rollback: capture rollback info for a step, run statements."""

from __future__ import annotations

from typing import Any

from console_api.core.sqlsafe import quote_ident, sql_literal
from console_api.core.tags import console_tags, source_for

from . import ddl
from .ddl import Parsed, qname
from .live import FEATURE_ID, LiveError, run_sql

STEP_TIMEOUT_S = 600.0


async def run_statement(ctx: Any, sql: str, user: str | None, release_id: int) -> tuple[str | None, str | None]:
    """Execute one statement. Returns (query_id, error message or None)."""
    if ctx.trino is None:
        return None, "Trino is unavailable"
    res = await ctx.trino.execute(
        sql, user=user, source=source_for(FEATURE_ID),
        client_tags=console_tags(FEATURE_ID, release=release_id), timeout_s=STEP_TIMEOUT_S,
    )
    return res.query_id, (res.error.message if res.error is not None else None)


async def _kind_of(ctx: Any, fqn: str, user: str | None) -> str | None:
    cat, sch, name = fqn.split(".")
    rows = await run_sql(
        ctx,
        f"SELECT table_type FROM {quote_ident(cat)}.information_schema.tables "
        f"WHERE table_schema = {sql_literal(sch)} AND table_name = {sql_literal(name)}",
        user,
    )
    if rows:
        return "view" if str(rows[0][0]).upper() == "VIEW" else "table"
    try:
        mv = await run_sql(
            ctx,
            "SELECT 1 FROM system.metadata.materialized_views "
            f"WHERE catalog_name = {sql_literal(cat)} AND schema_name = {sql_literal(sch)} AND name = {sql_literal(name)}",
            user,
        )
    except LiveError:
        return None
    return "mv" if mv else None


async def _columns(ctx: Any, fqn: str, user: str | None) -> dict[str, str]:
    cat, sch, name = fqn.split(".")
    rows = await run_sql(
        ctx,
        f"SELECT column_name, data_type FROM {quote_ident(cat)}.information_schema.columns "
        f"WHERE table_schema = {sql_literal(sch)} AND table_name = {sql_literal(name)} ORDER BY ordinal_position",
        user,
    )
    return {str(r[0]).lower(): str(r[1]).lower() for r in rows}


async def _view_sql(ctx: Any, fqn: str, user: str | None) -> str | None:
    cat, sch, name = fqn.split(".")
    rows = await run_sql(
        ctx,
        f"SELECT view_definition FROM {quote_ident(cat)}.information_schema.views "
        f"WHERE table_schema = {sql_literal(sch)} AND table_name = {sql_literal(name)}",
        user,
    )
    return str(rows[0][0]).strip() if rows and rows[0][0] else None


async def _mv_sql(ctx: Any, fqn: str, user: str | None) -> str | None:
    cat, sch, name = fqn.split(".")
    try:
        rows = await run_sql(
            ctx,
            "SELECT definition FROM system.metadata.materialized_views "
            f"WHERE catalog_name = {sql_literal(cat)} AND schema_name = {sql_literal(sch)} AND name = {sql_literal(name)}",
            user,
        )
    except LiveError:
        return None
    return str(rows[0][0]).strip() if rows and rows[0][0] else None


async def _snapshot_id(ctx: Any, fqn: str, user: str | None) -> int | None:
    cat, sch, name = fqn.split(".")
    if any('"' in part for part in (cat, sch, name)):  # identifiers are interpolated into a quoted reference
        return None
    try:
        rows = await run_sql(
            ctx, f'SELECT snapshot_id FROM "{cat}"."{sch}"."{name}$snapshots" ORDER BY committed_at DESC LIMIT 1', user
        )
    except LiveError:
        return None  # not an Iceberg table
    return int(rows[0][0]) if rows else None


async def capture_rollback(ctx: Any, p: Parsed, user: str | None) -> dict[str, Any]:
    """State to restore, recorded just before the step runs.

    {existed, snapshot_id, rollback_sql: [..], irreversible, note}"""
    info: dict[str, Any] = {"existed": False, "snapshot_id": None, "rollback_sql": [], "irreversible": False, "note": ""}
    k, obj = p.kind, p.object
    if not obj:
        info["note"] = "no automatic rollback for this statement"
        info["irreversible"] = k == "other"
        return info
    sql: list[str] = info["rollback_sql"]
    if p.level == "schema":
        cat, sch = obj.split(".")
        rows = await run_sql(
            ctx,
            f"SELECT 1 FROM {quote_ident(cat)}.information_schema.schemata WHERE schema_name = {sql_literal(sch)}",
            user,
        )
        info["existed"] = bool(rows)
        if k == "create_schema" and not rows:
            sql.append(f"DROP SCHEMA {qname(obj)}")
        elif k == "drop_schema":
            info["irreversible"], info["note"] = True, "a dropped schema cannot be restored"
        return info

    ek = await _kind_of(ctx, obj, user)
    info["existed"] = ek is not None
    q = qname(obj)
    if ek == "table":
        info["snapshot_id"] = await _snapshot_id(ctx, obj, user)
    if k == "create_table":
        if ek is None:
            sql.append(f"DROP TABLE {q}")
        elif p.or_replace:
            info["irreversible"], info["note"] = True, "the previous table was replaced; its data cannot be restored"
    elif k in ("create_view", "replace_view"):
        if ek is None:
            sql.append(f"DROP VIEW {q}")
        elif ek == "view" and k == "replace_view":
            old = await _view_sql(ctx, obj, user)
            if old:
                sql.append(f"CREATE OR REPLACE VIEW {q} AS\n{old}")
            else:
                info["irreversible"], info["note"] = True, "previous view definition could not be read"
    elif k in ("create_mv", "replace_mv"):
        if ek is None:
            sql.append(f"DROP MATERIALIZED VIEW {q}")
        elif ek == "mv" and k == "replace_mv":
            old = await _mv_sql(ctx, obj, user)
            if old:
                sql.append(f"CREATE OR REPLACE MATERIALIZED VIEW {q} AS\n{old}")
            else:
                info["irreversible"], info["note"] = True, "previous materialized view definition could not be read"
    elif k == "drop_view" and ek == "view":
        old = await _view_sql(ctx, obj, user)
        if old:
            sql.append(f"CREATE VIEW {q} AS\n{old}")
        else:
            info["irreversible"] = True
    elif k == "drop_mv" and ek == "mv":
        old = await _mv_sql(ctx, obj, user)
        if old:
            sql.append(f"CREATE MATERIALIZED VIEW {q} AS\n{old}")
        else:
            info["irreversible"] = True
    elif k == "drop_table" and ek == "table":
        info["irreversible"], info["note"] = True, "a dropped table cannot be restored"
    elif k in ddl.COLUMN_KINDS and ek == "table":
        cols = await _columns(ctx, obj, user)
        c = p.column or ""
        if k == "add_column" and c not in cols:
            sql.append(f'ALTER TABLE {q} DROP COLUMN "{c}"')
        elif k == "rename_column" and c in cols:
            sql.append(ddl.inverse_rename(p) or "")
        elif k == "drop_column" and c in cols:
            sql.append(f'ALTER TABLE {q} ADD COLUMN "{c}" {cols[c]}')
            info["note"] = "the column is re-added empty; its data is not restored"
        elif k == "alter_column_type" and c in cols:
            sql.append(f'ALTER TABLE {q} ALTER COLUMN "{c}" SET DATA TYPE {cols[c]}')
    elif k == "rename_table" and ek == "table":
        sql.append(ddl.inverse_rename(p) or "")
    elif k in ddl.DATA_KINDS and ek == "table":
        if info["snapshot_id"] is not None:
            sql.append(f"ALTER TABLE {q} EXECUTE rollback_to_snapshot({info['snapshot_id']})")
        else:
            info["irreversible"], info["note"] = True, "not an Iceberg table: no snapshot to roll back to"
    elif k in ("alter_table", "comment"):
        info["note"] = "no automatic rollback for this statement"
    info["rollback_sql"] = [s for s in sql if s]
    return info
