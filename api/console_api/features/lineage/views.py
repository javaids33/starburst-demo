"""View scanner: information_schema.views -> view nodes, view edges and column edges."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from console_api.core.sqlsafe import fqn, quote_ident

from .ingest import UPSERT_COLUMN_EDGE, UPSERT_EDGE, UPSERT_NODE
from .viewparse import parse_view

log = logging.getLogger("console.lineage")

SKIP_CATALOGS = {"system", "jmx"}
SOURCE = "console-internal-lineage"
STALE_DAYS = 30


async def _q(ctx: Any, sql: str) -> list[list[Any]]:
    res = await ctx.trino.execute(sql, source=SOURCE, user=ctx.settings.trino_user)
    if res.error:
        raise RuntimeError(getattr(res.error, "message", str(res.error)))
    return res.rows


async def list_catalogs(ctx: Any) -> list[str]:
    return [r[0] for r in await _q(ctx, "SHOW CATALOGS") if r[0] not in SKIP_CATALOGS]


async def fetch_views(ctx: Any, catalog: str) -> list[dict[str, Any]]:
    cat = quote_ident(catalog)
    rows = await _q(
        ctx,
        f"SELECT table_schema, table_name, view_definition FROM {cat}.information_schema.views "
        "WHERE table_schema <> 'information_schema'",
    )
    views = [{"schema": r[0], "name": r[1], "sql": r[2], "columns": []} for r in rows if r[2]]
    if not views:
        return views
    try:
        crow = await _q(
            ctx,
            f"SELECT table_schema, table_name, column_name FROM {cat}.information_schema.columns "
            "WHERE table_schema <> 'information_schema' ORDER BY table_schema, table_name, ordinal_position",
        )
    except Exception:
        crow = []
    cols: dict[tuple[str, str], list[str]] = {}
    for s, t, c in crow:
        cols.setdefault((s, t), []).append(c)
    for v in views:
        v["columns"] = cols.get((v["schema"], v["name"]), [])
    return views


async def apply_view(db: Any, catalog: str, view: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Parse one view and write its nodes/edges. Parse failures go to lineage_view_errors."""
    now = now or datetime.now(UTC)
    vfqn = fqn(catalog, view["schema"], view["name"])
    try:
        parsed = await asyncio.to_thread(
            parse_view, view["sql"], catalog, view["schema"], view.get("columns") or None
        )
    except Exception as e:
        await db.execute(
            "INSERT INTO lineage_view_errors (fqn, error, ts) VALUES (%s, %s, %s) "
            "ON CONFLICT (fqn) DO UPDATE SET error = EXCLUDED.error, ts = EXCLUDED.ts",
            vfqn, str(e)[:2000], now,
        )
        return {"fqn": vfqn, "ok": False, "error": str(e)}
    srcs = [t for t in parsed.tables if t != vfqn]
    async with db.transaction() as tx:
        await tx.execute(UPSERT_NODE, vfqn, "view", now, now)
        for s in srcs:
            await tx.execute(UPSERT_NODE, s, "table", now, now)
            await tx.execute(UPSERT_EDGE, s, vfqn, "view", now, now, s, vfqn, "view", None)
            await tx.execute("UPDATE lineage_edges SET run_count = GREATEST(run_count, 1) "
                             "WHERE src = %s AND dst = %s AND edge_type = 'view'", s, vfqn)
        await tx.execute(
            "UPDATE lineage_edges SET stale = true WHERE dst = %s AND edge_type = 'view' AND NOT (src = ANY(%s))",
            vfqn, srcs,
        )
        await tx.execute("DELETE FROM lineage_column_edges WHERE dst_table = %s AND edge_type = 'view'", vfqn)
        for st, sc, dc, tr in parsed.columns:
            if st == vfqn:
                continue
            await tx.execute(UPSERT_COLUMN_EDGE, st, sc, vfqn, dc, "view", tr, now)
        await tx.execute("DELETE FROM lineage_view_errors WHERE fqn = %s", vfqn)
    return {"fqn": vfqn, "ok": True, "tables": len(srcs), "columns": len(parsed.columns)}


async def mark_stale(db: Any) -> int:
    return await db.execute(
        "UPDATE lineage_edges SET stale = true WHERE NOT stale AND edge_type <> 'manual' "
        f"AND last_seen < now() - interval '{STALE_DAYS} days'"
    )


async def rescan(ctx: Any) -> dict[str, Any]:
    """Scan every catalog's views. Returns {catalogs, views, errors, stale_marked}."""
    if ctx.trino is None:
        raise RuntimeError("trino client unavailable")
    stats = {"catalogs": 0, "views": 0, "errors": 0, "stale_marked": 0}
    for cat in await list_catalogs(ctx):
        try:
            views = await fetch_views(ctx, cat)
        except Exception as e:
            ctx.log.info("lineage: skipping catalog %s (%s)", cat, e)
            continue
        stats["catalogs"] += 1
        for v in views:
            r = await apply_view(ctx.db, cat, v)
            stats["views"] += 1
            if not r["ok"]:
                stats["errors"] += 1
    stats["stale_marked"] = await mark_stale(ctx.db)
    return stats
