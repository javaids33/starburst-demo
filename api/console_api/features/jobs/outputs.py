"""Which tables does a job statement write? (query_events first, sqlglot parse as fallback)"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import sqlglot
from sqlglot import exp

from ...core.sqlsafe import fqn, parse_fqn

log = logging.getLogger("console.jobs")

_WRITE_KINDS = {"TABLE", "VIEW"}


def _target(t: Any, catalog: str | None, schema: str | None) -> str | None:
    if isinstance(t, exp.Schema):
        t = t.this
    if not isinstance(t, exp.Table) or not t.name:
        return None
    cat = t.catalog or catalog
    sch = t.db or schema
    if not cat or not sch:
        return None
    return fqn(cat, sch, t.name)


def write_targets(sql: str, catalog: str | None = None, schema: str | None = None) -> list[str]:
    """Tables written by `sql` (INSERT / CTAS / CREATE VIEW / MERGE / UPDATE / DELETE), canonical fqns."""
    try:
        trees = sqlglot.parse(sql, read="trino")
    except Exception:  # unparseable: no guess
        return []
    out: list[str] = []
    for tree in trees:
        if tree is None:
            continue
        t: str | None = None
        if isinstance(tree, exp.Insert | exp.Merge | exp.Update | exp.Delete):
            t = _target(tree.this, catalog, schema)
        elif isinstance(tree, exp.Create) and str(tree.args.get("kind") or "").upper() in _WRITE_KINDS:
            t = _target(tree.this, catalog, schema)
        if t and t not in out:
            out.append(t)
    return out


def normalize(name: str) -> str | None:
    try:
        parts = parse_fqn(name)
    except ValueError:
        return None
    parts = [p.split("$", 1)[0] for p in parts]
    if len(parts) != 3:
        return None
    return fqn(*parts)


async def statement_outputs(
    ctx: Any,
    sql: str,
    query_id: str | None,
    catalog: str | None,
    schema: str | None,
    *,
    wait_s: float = 2.0,
) -> list[str]:
    """output_table from query_events (the listener lags a little, so poll up to wait_s for writes),
    falling back to the sqlglot parse."""
    parsed = write_targets(sql, catalog, schema)
    if not parsed or not query_id:
        return parsed
    deadline = asyncio.get_running_loop().time() + wait_s
    while True:
        try:
            row = await ctx.db.fetchrow("SELECT output_table FROM query_events WHERE query_id = %s", query_id)
        except Exception:
            log.debug("query_events lookup failed", exc_info=True)
            row = None
        if row and row.get("output_table"):
            n = normalize(str(row["output_table"]))
            if n:
                return [n]
        if asyncio.get_running_loop().time() >= deadline:
            return parsed
        await asyncio.sleep(0.25)
