"""Usage ingest: query_events -> daily per-table / per-column aggregates (idempotent via usage_processed)."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import defaultdict
from datetime import date
from typing import Any

from console_api.core import watermark
from console_api.core.sqlsafe import strip_meta_suffix

CONSUMER = "usage"
BATCH = 500
RETENTION_DAYS = 400
SKIP_CATALOGS = frozenset({"system", "jmx"})
SKIP_SCHEMAS = frozenset({"information_schema", "system", "console_meta", "console", "console_public"})


def system_fqn_sql(col: str = "fqn") -> str:
    """SQL predicate that is true for system, metadata and console-internal objects (constants only)."""
    cats = ", ".join(f"'{c}'" for c in sorted(SKIP_CATALOGS))
    schemas = ", ".join(f"'{c}'" for c in sorted(SKIP_SCHEMAS))
    return (f"(split_part({col}, '.', 1) IN ({cats}) OR split_part({col}, '.', 2) IN ({schemas}) "
            f"OR strpos({col}, '$') > 0)")


async def purge_system(ctx: Any) -> None:
    """Drop already stored rows of objects that are now excluded (recompute for rows stored before the exclusion)."""
    for table in ("usage_table_daily", "usage_column_daily", "usage_product_members"):
        await ctx.db.execute(f"DELETE FROM {table} WHERE {system_fqn_sql()}")
SKIP_TAG = "feature:quality_checks"
POLL_S = 10.0

log = logging.getLogger("console.usage")


def canon(name: str | None) -> str | None:
    """Canonical lowercase 3-part table fqn without $suffix; None when not a table or excluded."""
    if not name:
        return None
    parts = [p.strip('"').lower() for p in str(name).split(".")]
    if len(parts) != 3 or not all(parts):
        return None
    parts[2] = strip_meta_suffix(parts[2])[0]
    if parts[0] in SKIP_CATALOGS or parts[1] in SKIP_SCHEMAS or not parts[2]:
        return None
    return ".".join(parts)


_PHYS_SUFFIX = re.compile(r"__v\d+$")


def logical(fqn: str, mvs: frozenset[str] | set[str]) -> str:
    """iceberg.s.mv__v3 -> iceberg.s.mv when `iceberg.s.mv` is a managed MV; anything else is unchanged."""
    base = _PHYS_SUFFIX.sub("", fqn)
    return base if base != fqn and base in mvs else fqn


async def mv_names(db: Any) -> frozenset[str]:
    """Lowercase fqns of registered managed MVs (empty when the managed_mv feature is not installed)."""
    try:
        rows = await db.fetch("SELECT catalog, schema_name, name FROM managed_mv_defs")
    except Exception:
        return frozenset()
    return frozenset(f"{r['catalog']}.{r['schema_name']}.{r['name']}".lower() for r in rows)


def extract_tables(row: dict[str, Any], mvs: frozenset[str] | set[str] = frozenset()) -> list[str]:
    """Tables read: input_tables when present, else tables (deduped, sorted, system catalogs excluded).
    Versioned physical tables of managed MVs (`mv__vN`) count as the MV itself."""
    raw = list(row.get("input_tables") or []) or list(row.get("tables") or [])
    return sorted({logical(f, mvs) for f in (canon(t) for t in raw) if f})


def extract_columns(row: dict[str, Any], mvs: frozenset[str] | set[str] = frozenset()) -> dict[str, set[str]]:
    """{fqn: {column}} from io_inputs[].columns (entries are names or {name|columnName: ...})."""
    out: dict[str, set[str]] = defaultdict(set)
    for inp in row.get("io_inputs") or []:
        f = canon(inp.get("fqn")) or canon(
            ".".join(str(inp.get(k) or "") for k in ("catalogName", "schema", "table"))
        )
        if not f:
            continue
        f = logical(f, mvs)
        for c in inp.get("columns") or []:
            name = c if isinstance(c, str) else (c.get("name") or c.get("columnName") if isinstance(c, dict) else None)
            if name:
                out[f].add(str(name).lower())
    return out


def skip_row(row: dict[str, Any]) -> bool:
    return SKIP_TAG in (row.get("client_tags") or [])


def row_day(row: dict[str, Any]) -> date:
    ts = row.get("end_time") or row.get("received_at")
    if ts is None:
        return date.today()
    return ts.date() if hasattr(ts, "date") else ts


_UPSERT_TABLE = (
    "INSERT INTO usage_table_daily (day, fqn, user_name, queries, bytes_read, rows_read, failed) "
    "VALUES (%s, %s, %s, 1, %s, %s, %s) ON CONFLICT (day, fqn, user_name) DO UPDATE SET "
    "queries = usage_table_daily.queries + 1, bytes_read = usage_table_daily.bytes_read + EXCLUDED.bytes_read, "
    "rows_read = usage_table_daily.rows_read + EXCLUDED.rows_read, failed = usage_table_daily.failed + EXCLUDED.failed"
)
_UPSERT_COL = (
    "INSERT INTO usage_column_daily (day, fqn, column_name, user_name, queries) VALUES (%s, %s, %s, %s, 1) "
    "ON CONFLICT (day, fqn, column_name, user_name) DO UPDATE SET queries = usage_column_daily.queries + 1"
)


async def process_row(tx: Any, row: dict[str, Any], mvs: frozenset[str] | set[str] = frozenset()) -> bool:
    """Aggregate one completed query. Returns False when it was already processed or contributes nothing."""
    n = await tx.execute(
        "INSERT INTO usage_processed (query_id) VALUES (%s) ON CONFLICT (query_id) DO NOTHING", row["query_id"]
    )
    if n == 0:
        return False
    if skip_row(row):
        return False
    tables = extract_tables(row, mvs)
    if not tables:
        return False
    day = row_day(row)
    user = row.get("user_name") or "unknown"
    failed = 1 if (row.get("state") == "FAILED" or row.get("error_code")) else 0
    share_b = int((row.get("physical_input_bytes") or 0) // len(tables))
    share_r = int((row.get("physical_input_rows") or 0) // len(tables))
    for f in tables:
        await tx.execute(_UPSERT_TABLE, day, f, user, share_b, share_r, failed)
    for f, cols in extract_columns(row, mvs).items():
        if f not in tables:
            continue
        for c in sorted(cols):
            await tx.execute(_UPSERT_COL, day, f, c, user)
    return True


async def ingest_once(ctx: Any, limit: int = BATCH) -> int:
    """Process one watermark batch. Returns the number of rows read from query_events."""
    async with watermark.batch(ctx, CONSUMER, limit=limit) as rows:
        if rows:
            mvs = await mv_names(ctx.db)
            async with ctx.db.transaction() as tx:
                for r in rows:
                    await process_row(tx, r, mvs)
    return len(rows)


_VER = "regexp_replace(t.fqn, '__v[0-9]+$', '')"


async def merge_versions(ctx: Any) -> None:
    """Fold usage rows recorded against a managed MV's versioned tables (`mv__vN`) into the MV's logical fqn."""
    mvs = sorted(await mv_names(ctx.db))
    if not mvs:
        return
    await ctx.db.execute(
        f"WITH moved AS (DELETE FROM usage_table_daily t "
        f"WHERE t.fqn ~ '__v[0-9]+$' AND {_VER} = ANY(%s) RETURNING t.*) "
        f"INSERT INTO usage_table_daily (day, fqn, user_name, queries, bytes_read, rows_read, failed) "
        f"SELECT day, regexp_replace(fqn, '__v[0-9]+$', ''), user_name, sum(queries), sum(bytes_read), "
        f"sum(rows_read), sum(failed) FROM moved GROUP BY 1, 2, 3 ON CONFLICT (day, fqn, user_name) DO UPDATE SET "
        f"queries = usage_table_daily.queries + EXCLUDED.queries, "
        f"bytes_read = usage_table_daily.bytes_read + EXCLUDED.bytes_read, "
        f"rows_read = usage_table_daily.rows_read + EXCLUDED.rows_read, "
        f"failed = usage_table_daily.failed + EXCLUDED.failed",
        mvs,
    )
    await ctx.db.execute(
        f"WITH moved AS (DELETE FROM usage_column_daily t "
        f"WHERE t.fqn ~ '__v[0-9]+$' AND {_VER} = ANY(%s) RETURNING t.*) "
        f"INSERT INTO usage_column_daily (day, fqn, column_name, user_name, queries) "
        f"SELECT day, regexp_replace(fqn, '__v[0-9]+$', ''), column_name, user_name, sum(queries) FROM moved "
        f"GROUP BY 1, 2, 3, 4 ON CONFLICT (day, fqn, column_name, user_name) DO UPDATE SET "
        f"queries = usage_column_daily.queries + EXCLUDED.queries",
        mvs,
    )


async def prune(ctx: Any, days: int = RETENTION_DAYS) -> None:
    await purge_system(ctx)
    await ctx.db.execute("DELETE FROM usage_table_daily WHERE day < current_date - %s::int", days)
    await ctx.db.execute("DELETE FROM usage_column_daily WHERE day < current_date - %s::int", days)
    await ctx.db.execute("DELETE FROM usage_processed WHERE processed_at < now() - make_interval(days => %s)", days)


async def run(ctx: Any) -> None:
    last_prune = 0.0
    while True:
        try:
            await merge_versions(ctx)
            while await ingest_once(ctx) >= BATCH:
                pass
            if time.monotonic() - last_prune > 3600:
                await prune(ctx)
                last_prune = time.monotonic()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("usage ingest failed")
        await asyncio.sleep(POLL_S)
