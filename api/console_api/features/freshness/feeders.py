"""Feeders: query_events consumer (data changes only) and the Iceberg snapshot scanner."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from console_api.core import sqlsafe, watermark

from .service import FreshnessService, is_maintenance, maybe_await

log = logging.getLogger("console.freshness")

CONSUMER = "freshness"
BATCH_SIZE = 20
SNAPSHOT_OPS = "('append','overwrite','delete')"
SCAN_SOURCE = "console-internal"


# ---- 1. events ---------------------------------------------------------------------------------
def select_changes(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """query_events rows -> {output fqn: newest data-changing row}. Pure."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r.get("state") != "FINISHED" or not r.get("output_table"):
            continue
        if not (r.get("written_rows") or 0) > 0 or not r.get("end_time"):
            continue
        if is_maintenance(r.get("query_type"), r.get("sql")):
            continue
        cur = out.get(r["output_table"])
        if cur is None or r["end_time"] >= cur["end_time"]:
            out[r["output_table"]] = r
    return out


async def process_events(ctx: Any, svc: FreshnessService, limit: int = 500) -> tuple[int, int]:
    """One watermark batch. Returns (rows seen, tables updated)."""
    n = 0
    async with watermark.batch(ctx, CONSUMER, limit=limit) as rows:
        seen = len(rows)
        changes = select_changes(rows)
        settings = None
        for fqn, r in changes.items():
            if await svc.upsert_event(fqn, r["end_time"], r.get("user_name"), r.get("query_id")):
                n += 1
                if settings is None:
                    settings = await svc.get_settings()
                if settings.get("stamp_comments"):
                    await svc.maybe_stamp(fqn, r["end_time"], settings)
    return seen, n


# ---- 2. snapshot scan --------------------------------------------------------------------------
def to_dt(v: Any) -> datetime | None:
    if v is None:
        return None
    try:
        return datetime.fromtimestamp(float(v), tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def snapshot_select(catalog: str, schema: str, table: str) -> str:
    ref = sqlsafe.meta_table(catalog, schema, table, "snapshots")
    return (
        f"SELECT {sqlsafe.sql_literal(schema)} AS s, {sqlsafe.sql_literal(table)} AS t, "
        f"to_unixtime(max(committed_at)) AS ts, max_by(snapshot_id, committed_at) AS sid "
        f"FROM {ref} WHERE operation IN {SNAPSHOT_OPS}"
    )


def batched_sql(catalog: str, tables: list[tuple[str, str]]) -> str:
    """One UNION ALL over up to BATCH_SIZE tables."""
    return "\nUNION ALL\n".join(snapshot_select(catalog, s, t) for s, t in tables)


def chunks(items: list[Any], n: int) -> list[list[Any]]:
    return [items[i : i + n] for i in range(0, len(items), n)]


async def iceberg_catalogs(ctx: Any) -> list[str]:
    res = await ctx.trino.execute_checked(
        "SELECT catalog_name FROM system.metadata.catalogs WHERE connector_name IN ('iceberg')", source=SCAN_SOURCE
    )
    return [str(r[0]) for r in res.rows]


async def list_objects(ctx: Any, catalog: str) -> list[tuple[str, str, str]]:
    """[(schema, name, 'table'|'view')] for one catalog, skipping information_schema and $-suffixed names."""
    sqlsafe.validate_ident(catalog)
    res = await ctx.trino.execute_checked(
        f'SELECT table_schema, table_name, table_type FROM "{catalog}".information_schema.tables '
        "WHERE table_schema NOT IN ('information_schema', 'system')",
        source=SCAN_SOURCE,
    )
    out = []
    for s, t, ty in res.rows:
        if "$" in str(t):
            continue
        out.append((str(s), str(t), "view" if str(ty).upper() == "VIEW" else "table"))
    return out


async def _scan_batch(ctx: Any, svc: FreshnessService, catalog: str, batch: list[tuple[str, str]]) -> int:
    """Returns the number of tables whose snapshot info was read. A failing batch falls back to one query each."""
    valid = []
    for s, t in batch:
        try:
            sqlsafe.meta_table(catalog, s, t, "snapshots")
            valid.append((s, t))
        except ValueError:
            log.debug("skipping non-simple identifier %s.%s.%s", catalog, s, t)
    if not valid:
        return 0
    try:
        res = await ctx.trino.execute_checked(batched_sql(catalog, valid), source=SCAN_SOURCE)
        rows = res.rows
    except Exception:
        rows = []
        for s, t in valid:
            try:
                r = await ctx.trino.execute_checked(batched_sql(catalog, [(s, t)]), source=SCAN_SOURCE)
                rows.extend(r.rows)
            except Exception as e:
                log.warning("snapshot scan failed for %s.%s.%s: %s", catalog, s, t, e)
    n = 0
    for s, t, ts, sid in rows:
        await svc.upsert_snapshot(catalog, str(s), str(t), to_dt(ts), int(sid) if sid is not None else None)
        n += 1
    return n


async def _view_upstream(ctx: Any, fqn: str) -> list[str] | None:
    lineage = ctx.registry.service("lineage")
    if lineage is None:
        return None
    try:
        items = await maybe_await(lineage.upstream(fqn, 10))
        return [i["fqn"] if isinstance(i, dict) else str(i) for i in items or []]
    except Exception as e:
        log.debug("lineage.upstream(%s) failed: %s", fqn, e)
        return None


async def scan_catalog(ctx: Any, svc: FreshnessService, catalog: str) -> dict[str, int]:
    objects = await list_objects(ctx, catalog)
    tables = [(s, t) for s, t, k in objects if k == "table"]
    views = [(s, t) for s, t, k in objects if k == "view"]
    scanned = 0
    for batch in chunks(tables, BATCH_SIZE):
        try:
            scanned += await _scan_batch(ctx, svc, catalog, batch)
        except Exception as e:  # never let one batch stop the scan
            log.warning("scan batch failed in %s: %s", catalog, e)
    for s, t in views:
        up = await _view_upstream(ctx, f"{catalog}.{s}.{t}")
        at = await svc.latest_of(up) if up else None
        await svc.upsert_view(catalog, s, t, at)
    dropped = await svc.mark_dropped(catalog, [(s, t) for s, t, _ in objects])
    return {"tables": len(tables), "views": len(views), "scanned": scanned, "dropped": dropped}


async def scan_once(ctx: Any, svc: FreshnessService) -> dict[str, Any]:
    if ctx.trino is None:
        return {"catalogs": {}, "error": "trino unavailable"}
    out: dict[str, Any] = {}
    try:
        catalogs = await iceberg_catalogs(ctx)
    except Exception as e:
        log.warning("freshness: cannot list catalogs: %s", e)
        return {"catalogs": {}, "error": str(e)}
    for c in catalogs:
        try:
            out[c] = await scan_catalog(ctx, svc, c)
        except Exception as e:
            log.warning("freshness: scan of catalog %s failed: %s", c, e)
            out[c] = {"error": str(e)}
    return {"catalogs": out}
