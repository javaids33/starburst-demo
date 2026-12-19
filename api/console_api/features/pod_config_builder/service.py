"""Validation against Trino metadata and table sizing for the config builder (reads run as the caller)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import sqlglot
from fastapi import HTTPException
from sqlglot import exp

from console_api.core.context import Ctx
from console_api.core.sqlsafe import fqn, meta_table, sql_literal, validate_ident
from console_api.core.tags import console_tags

FEATURE_ID = "pod_config_builder"
SOURCE = f"console-{FEATURE_ID}"
CATALOG = "iceberg"
MAX_FILTER_CHARS = 1000


@dataclass
class Table:
    """Metadata for one Iceberg table: its canonical fqn and the lowercase column names."""

    fqn: str
    columns: list[str]


def ident(value: str, what: str) -> str:
    name = (value or "").strip().lower()
    try:
        validate_ident(name)
    except ValueError:
        raise HTTPException(422, f"invalid {what} {value!r}") from None
    return name


def normalise_table_name(schema: str, table: str) -> tuple[str, str]:
    return ident(schema, "schema"), ident(table, "table name")


def validate_filter(text: str | None) -> str | None:
    """A row filter is a single SQL condition placed in the sidecar config. Reject statements and subqueries."""
    if text is None or not text.strip():
        return None
    s = text.strip()
    if len(s) > MAX_FILTER_CHARS or ";" in s:
        raise HTTPException(422, f"filter must be one condition of at most {MAX_FILTER_CHARS} characters, no ';'")
    try:
        expr = sqlglot.parse_one(s, read="trino")
    except sqlglot.errors.ParseError as e:
        raise HTTPException(422, f"filter is not a valid SQL condition: {e}") from None
    if expr is None or expr.find(exp.Select, exp.Union, exp.Subquery, exp.Insert, exp.Delete, exp.Update):
        raise HTTPException(422, "filter must be a single condition without subqueries or statements")
    return s


async def _query(ctx: Ctx, sql: str, user: str) -> list[list[Any]]:
    if ctx.trino is None:
        raise HTTPException(503, "Trino is not available")
    res = await ctx.trino.execute(sql, user=str(user), source=SOURCE, client_tags=console_tags(FEATURE_ID))
    if res.error:
        raise HTTPException(502, res.error.message)
    return res.rows


async def load_table(ctx: Ctx, user: str, schema: str, table: str) -> Table:
    """Lookup of columns in information_schema; 422 naming the table when it does not exist."""
    full = fqn(CATALOG, schema, table)
    rows = await _query(
        ctx,
        f'SELECT column_name FROM "{CATALOG}".information_schema.columns '
        f"WHERE table_schema = {sql_literal(schema)} AND table_name = {sql_literal(table)} "
        "ORDER BY ordinal_position",
        user,
    )
    if not rows:
        raise HTTPException(422, f"unknown table {full}")
    return Table(fqn=full, columns=[str(r[0]).lower() for r in rows])


def check_columns(table: Table, requested: list[str]) -> tuple[str, ...]:
    names = []
    known = set(table.columns)
    for raw in requested:
        col = ident(raw, "column")
        if col not in known:
            raise HTTPException(422, f"unknown column {col!r} in {table.fqn}")
        if col not in names:
            names.append(col)
    return tuple(names)


async def table_bytes(ctx: Ctx, user: str, schema: str, table: str) -> int:
    """Live data size: sum(file_size_in_bytes) over the table's $files metadata."""
    rows = await _query(
        ctx,
        f"SELECT coalesce(sum(file_size_in_bytes), 0) FROM {meta_table(CATALOG, schema, table, 'files')}",
        user,
    )
    return int(rows[0][0]) if rows and rows[0][0] is not None else 0
