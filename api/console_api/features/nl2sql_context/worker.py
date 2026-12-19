"""Crawler (every 10 min, idempotent): catalog metadata + samples + join co-occurrence into nl2sql_context_*."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from console_api.core.sqlsafe import fqn as make_fqn
from console_api.core.tags import console_tags

INTERVAL_S = 600.0
SOURCE = "console-internal"
ALWAYS_EXCLUDED = {"system", "jmx"}
EXCLUDE_ENV = "CONSOLE_NL2SQL_EXCLUDE_CATALOGS"  # comma separated extra catalogs to skip
SAMPLE_ROWS = 3
SAMPLE_SCHEMAS = {"tpch": ("tiny",), "tpcds": ("tiny",), "iceberg": ("demo",)}  # exact names; iceberg also demo_*
SENSITIVE_VIEW = "gov_tags_sensitive_columns"


def _q(ident: str) -> str:
    return '"' + str(ident).replace('"', '""') + '"'


def excluded_catalogs() -> set[str]:
    extra = {p.strip().lower() for p in os.environ.get(EXCLUDE_ENV, "").split(",") if p.strip()}
    return ALWAYS_EXCLUDED | extra


def sample_allowed(catalog: str, schema: str) -> bool:
    if catalog not in SAMPLE_SCHEMAS:
        return False
    return schema in SAMPLE_SCHEMAS[catalog] or (catalog == "iceberg" and schema.startswith("demo_"))


def _tctx(ctx: Any, **kw: Any) -> dict[str, Any]:
    return {"source": SOURCE, "client_tags": console_tags("nl2sql_context", **kw)}


async def load_sensitive(ctx: Any) -> tuple[set[tuple[str, str, str, str]], bool]:
    """(set of (catalog, schema, table, column) with column '*' for whole table, view_exists)."""
    db = ctx.db
    view = f"{getattr(db, 'public_schema', 'console_public')}.{SENSITIVE_VIEW}"
    try:
        if not await db.fetchval("SELECT to_regclass(%s)", view):
            return set(), False
        rows = await db.fetch(f"SELECT catalog, schema_name, table_name, column_name FROM {view}")
    except Exception:
        ctx.log.warning("sensitive-columns view unavailable", exc_info=True)
        return set(), False
    return {(r["catalog"], r["schema_name"], r["table_name"], r["column_name"]) for r in rows}, True


async def crawl_catalog(ctx: Any, catalog: str, sensitive: set[tuple[str, str, str, str]]) -> list[dict[str, Any]]:
    kw = _tctx(ctx)
    cq = _q(catalog)
    res = await ctx.trino.execute_checked(
        "SELECT table_schema, table_name, column_name, data_type, comment "
        f"FROM {cq}.information_schema.columns WHERE table_schema <> 'information_schema' "
        "ORDER BY table_schema, table_name, ordinal_position",
        catalog=catalog, **kw,
    )  # fmt: skip
    comments: dict[tuple[str, str], str] = {}
    try:
        cres = await ctx.trino.execute_checked(
            "SELECT schema_name, table_name, comment FROM system.metadata.table_comments "
            f"WHERE catalog_name = '{catalog.replace(chr(39), chr(39) * 2)}' AND comment IS NOT NULL",
            **kw,
        )
        comments = {(r[0], r[1]): r[2] for r in cres.rows}
    except Exception:
        ctx.log.info("table comments unavailable for %s", catalog)
    tables: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for schema, table, col, typ, cm in res.rows:
        if (catalog, schema, table, col) in sensitive:
            continue  # sensitive column: omitted entirely
        tables.setdefault((schema, table), []).append({"name": col, "type": typ, "comment": cm})
    out = []
    for (schema, table), cols in tables.items():
        sample = None
        if sample_allowed(catalog, schema) and (catalog, schema, table, "*") not in sensitive and cols:
            try:
                sres = await ctx.trino.execute_checked(
                    f"SELECT {', '.join(_q(c['name']) for c in cols)} FROM {cq}.{_q(schema)}.{_q(table)} "
                    f"LIMIT {SAMPLE_ROWS}",
                    **kw,
                )
                names = [c["name"] for c in cols]
                sample = [dict(zip(names, (None if v is None else v for v in r), strict=False)) for r in sres.rows]
            except Exception:
                ctx.log.info("sample failed for %s.%s.%s", catalog, schema, table)
        out.append(
            {
                "fqn": make_fqn(catalog, schema, table),
                "comment": comments.get((schema, table)),
                "columns": cols,
                "sample_rows": sample,
            }
        )
    return out


async def store_catalog(ctx: Any, catalog: str, rows: list[dict[str, Any]], pop: dict[str, int]) -> None:
    db = ctx.db
    await db.executemany(
        "INSERT INTO nl2sql_context_tables (fqn, comment, columns, popularity, sample_rows, updated_at) "
        "VALUES (%s, %s, %s::jsonb, %s, %s::jsonb, now()) ON CONFLICT (fqn) DO UPDATE SET "
        "comment = EXCLUDED.comment, columns = EXCLUDED.columns, popularity = EXCLUDED.popularity, "
        "sample_rows = EXCLUDED.sample_rows, updated_at = now()",
        [
            (
                r["fqn"], r["comment"], json.dumps(r["columns"], default=str), pop.get(r["fqn"], 0),
                None if r["sample_rows"] is None else json.dumps(r["sample_rows"], default=str),
            )
            for r in rows
        ],
    )  # fmt: skip
    await db.execute(
        "DELETE FROM nl2sql_context_tables WHERE split_part(fqn, '.', 1) = %s AND NOT (fqn = ANY(%s))",
        catalog, [r["fqn"] for r in rows],
    )  # fmt: skip


async def load_popularity(ctx: Any) -> dict[str, int]:
    try:
        rows = await ctx.db.fetch("SELECT fqn, reads_30d FROM usage_popularity")
    except Exception:
        ctx.log.info("usage_popularity unavailable; popularity = 0")
        return {}
    return {r["fqn"]: int(r["reads_30d"] or 0) for r in rows}


async def refresh_joins(ctx: Any) -> int:
    rows = await ctx.db.fetch(
        "SELECT a, b, count(*)::int AS count FROM ("
        " SELECT DISTINCT e.query_id, x AS a, y AS b FROM query_events e, unnest(e.tables) x, unnest(e.tables) y"
        " WHERE x < y AND NOT e.internal AND e.end_time > now() - interval '30 days') p "
        "GROUP BY a, b ORDER BY count(*) DESC LIMIT 5000"
    )
    async with ctx.db.transaction() as tx:
        await tx.execute("DELETE FROM nl2sql_context_joins")
        if rows:
            await tx.executemany(
                "INSERT INTO nl2sql_context_joins (a, b, count) VALUES (%s, %s, %s)",
                [(r["a"], r["b"], r["count"]) for r in rows],
            )
    return len(rows)


async def process_once(ctx: Any) -> dict[str, Any]:
    if ctx.trino is None:
        return {"catalogs": [], "skipped": [], "tables": 0, "joins": 0}
    skip = excluded_catalogs()
    cats = await ctx.trino.execute_checked("SHOW CATALOGS", **_tctx(ctx))
    sensitive, _ = await load_sensitive(ctx)
    pop = await load_popularity(ctx)
    done: list[str] = []
    skipped: list[str] = []
    n = 0
    for name in (r[0] for r in cats.rows):
        if name.lower() in skip:
            continue
        try:
            rows = await crawl_catalog(ctx, name, sensitive)
            await store_catalog(ctx, name, rows, pop)
            done.append(name)
            n += len(rows)
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.warning("nl2sql_context: catalog %s skipped", name, exc_info=True)
            skipped.append(name)
    try:
        joins = await refresh_joins(ctx)
    except Exception:
        ctx.log.warning("nl2sql_context: join refresh failed", exc_info=True)
        joins = 0
    return {"catalogs": done, "skipped": skipped, "tables": n, "joins": joins}


async def run(ctx: Any) -> None:
    while True:
        try:
            await process_once(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("nl2sql_context worker pass failed")
        await asyncio.sleep(INTERVAL_S)
