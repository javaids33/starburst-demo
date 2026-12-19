"""Sampling, sample storage, retention and read queries for storage_growth.

Per Iceberg table (sources verified on Trino 484):
- SUM(file_size_in_bytes), COUNT(*), SUM(record_count), COUNT_IF(file_size_in_bytes < 32 MiB) FROM "t$files"
- COUNT(*) FROM "t$snapshots"
- location from "t$properties" (key 'location', else the write data path)

Every Trino query goes through core.trino (source console-internal: crawls are not user workload).
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime
from typing import Any

from console_api.core.sqlsafe import sql_literal
from console_api.core.tags import console_tags

log = logging.getLogger("console.storage_growth")

FEATURE_ID = "storage_growth"
INTERNAL_SOURCE = "console-internal"
SMALL_FILE_BYTES = 32 * 1024 * 1024
TABLE_TIMEOUT_S = 60.0
CONCURRENCY = 4
TABLES_PER_RUN = 500
RETENTION_DAYS = 90
DEFAULT_SAMPLE_MINUTES = 60
LOCATION_KEYS = ("location", "write.data.path", "write.object-storage.path")

_cursor = 0  # round-robin position over the table list (single uvicorn process)


class SampleError(Exception):
    """A Trino call failed or the client is missing; the table (or run) is skipped, never fatal."""


def sample_interval_s() -> float:
    """CONSOLE_STORAGE_SAMPLE_MINUTES (default 60), at least one minute."""
    try:
        minutes = float(os.environ.get("CONSOLE_STORAGE_SAMPLE_MINUTES", DEFAULT_SAMPLE_MINUTES))
    except ValueError:
        minutes = DEFAULT_SAMPLE_MINUTES
    return max(minutes, 1.0) * 60.0


def _q(name: str) -> str:
    """Double-quoted identifier (any name Trino accepts, `$` included)."""
    return '"' + str(name).replace('"', '""') + '"'


def _ref(catalog: str, schema: str, table: str, kind: str | None = None) -> str:
    name = table if kind is None else f"{table}${kind}"
    return f"{_q(catalog)}.{_q(schema)}.{_q(name)}"


def _tags() -> list[str]:
    return console_tags(FEATURE_ID, kind="sampler")


async def _rows(trino: Any, sql: str, timeout_s: float | None = None) -> list[list[Any]]:
    if trino is None:
        raise SampleError("trino client is not available")
    try:
        res = await trino.execute(sql, source=INTERNAL_SOURCE, client_tags=_tags(), timeout_s=timeout_s)
    except Exception as e:  # transport, protocol
        raise SampleError(str(e) or e.__class__.__name__) from e
    if res.error is not None:
        raise SampleError(res.error.message)
    return [list(r) for r in res.rows]


async def list_tables(trino: Any) -> list[tuple[str, str, str]]:
    """(catalog, schema, table) for every BASE TABLE in every Iceberg catalog. Views are skipped."""
    catalogs = await _rows(
        trino, "SELECT catalog_name FROM system.metadata.catalogs WHERE connector_name = 'iceberg' ORDER BY 1"
    )
    out: list[tuple[str, str, str]] = []
    for (catalog,) in catalogs:
        try:
            rows = await _rows(
                trino,
                f"SELECT table_schema, table_name FROM {_q(catalog)}.information_schema.tables "
                "WHERE table_type = 'BASE TABLE' AND table_schema <> 'information_schema' ORDER BY 1, 2",
            )
        except SampleError as e:
            log.warning("listing tables of %s failed: %s", catalog, e)
            continue
        out.extend((catalog, str(s), str(t)) for s, t in rows)
    return out


def pick_round_robin(tables: list[tuple[str, str, str]], cap: int = TABLES_PER_RUN) -> list[tuple[str, str, str]]:
    """Up to `cap` tables, continuing where the previous run stopped so every table is sampled eventually."""
    global _cursor
    if len(tables) <= cap:
        return list(tables)
    start = _cursor % len(tables)
    chosen = [tables[(start + i) % len(tables)] for i in range(cap)]
    _cursor = (start + cap) % len(tables)
    return chosen


def _int(v: Any) -> int:
    return 0 if v is None else int(v)


async def sample_table(trino: Any, catalog: str, schema: str, table: str) -> dict[str, Any]:
    """One table's size metrics. Raises SampleError when any of its metadata reads fails."""
    files = await _rows(
        trino,
        "SELECT coalesce(sum(file_size_in_bytes), 0), count(*), coalesce(sum(record_count), 0), "
        f"count_if(file_size_in_bytes < {SMALL_FILE_BYTES}) FROM {_ref(catalog, schema, table, 'files')}",
        TABLE_TIMEOUT_S,
    )
    snaps = await _rows(trino, f"SELECT count(*) FROM {_ref(catalog, schema, table, 'snapshots')}", TABLE_TIMEOUT_S)
    props = await _rows(
        trino,
        f"SELECT key, value FROM {_ref(catalog, schema, table, 'properties')} "
        f"WHERE key IN ({', '.join(sql_literal(k) for k in LOCATION_KEYS)})",
        TABLE_TIMEOUT_S,
    )
    by_key = {str(k): v for k, v in props}
    location = next((by_key[k] for k in LOCATION_KEYS if by_key.get(k)), None)
    f = files[0] if files else [0, 0, 0, 0]
    return {
        "total_bytes": _int(f[0]),
        "file_count": _int(f[1]),
        "record_count": _int(f[2]),
        "snapshot_count": _int(snaps[0][0]) if snaps else 0,
        "small_file_count": _int(f[3]),
        "location": location,
    }


async def sample_all(ctx: Any, now: datetime | None = None, *, cap: int = TABLES_PER_RUN) -> dict[str, Any]:
    """One sampler run: list tables, sample up to `cap` of them (CONCURRENCY at a time), store the rows."""
    sampled_at = now or datetime.now(UTC)
    if ctx.trino is None:
        return {"sampled_at": sampled_at.isoformat(), "error": "trino client is not available", "stored": 0}
    try:
        tables = await list_tables(ctx.trino)
    except SampleError as e:
        log.warning("storage sample skipped: %s", e)
        return {"sampled_at": sampled_at.isoformat(), "error": str(e), "stored": 0}
    chosen = pick_round_robin(tables, cap)
    sem = asyncio.Semaphore(CONCURRENCY)
    failed: list[str] = []

    async def one(t: tuple[str, str, str]) -> dict[str, Any] | None:
        async with sem:
            try:
                return await asyncio.wait_for(sample_table(ctx.trino, *t), TABLE_TIMEOUT_S + 5)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # SampleError, timeout, anything else: the table is skipped
                failed.append(".".join(t))
                log.warning("storage sample of %s failed: %s", ".".join(t), e)
                return None

    results = await asyncio.gather(*(one(t) for t in chosen))
    rows = [
        (sampled_at, c, s, t, r["total_bytes"], r["file_count"], r["record_count"], r["snapshot_count"],
         r["small_file_count"], r["location"])
        for (c, s, t), r in zip(chosen, results, strict=True)
        if r is not None
    ]
    if rows:
        await store_rows(ctx.db, rows)
    return {
        "sampled_at": sampled_at.isoformat(),
        "total_tables": len(tables),
        "sampled": len(chosen),
        "stored": len(rows),
        "failed": failed,
    }


async def store_rows(db: Any, rows: list[tuple[Any, ...]]) -> None:
    await db.executemany(
        "INSERT INTO storage_growth_samples (sampled_at, catalog, schema_name, table_name, total_bytes, file_count, "
        "record_count, snapshot_count, small_file_count, location) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (sampled_at, catalog, schema_name, table_name) DO UPDATE SET "
        "total_bytes = EXCLUDED.total_bytes, file_count = EXCLUDED.file_count, "
        "record_count = EXCLUDED.record_count, snapshot_count = EXCLUDED.snapshot_count, "
        "small_file_count = EXCLUDED.small_file_count, location = EXCLUDED.location",
        rows,
    )


# Keep, for samples older than RETENTION_DAYS, only the newest sample of each table per calendar day.
PRUNE_SQL = """
DELETE FROM storage_growth_samples
WHERE sampled_at < now() - (%s::int * interval '1 day')
  AND (sampled_at, catalog, schema_name, table_name) NOT IN (
      SELECT DISTINCT ON (catalog, schema_name, table_name, date_trunc('day', sampled_at))
             sampled_at, catalog, schema_name, table_name
      FROM storage_growth_samples
      WHERE sampled_at < now() - (%s::int * interval '1 day')
      ORDER BY catalog, schema_name, table_name, date_trunc('day', sampled_at), sampled_at DESC)
"""


async def prune(db: Any, retention_days: int = RETENTION_DAYS) -> int:
    return await db.execute(PRUNE_SQL, retention_days, retention_days)


SERIES_COLS = (
    "sum(total_bytes)::bigint AS total_bytes, sum(file_count)::bigint AS file_count, "
    "sum(record_count)::bigint AS record_count, sum(snapshot_count)::bigint AS snapshot_count, "
    "sum(small_file_count)::bigint AS small_file_count, count(*)::int AS tables"
)


async def series(db: Any, level: str, catalog: str, schema: str | None, table: str | None, days: int) -> list[dict]:
    """Per-sample totals for the scope: the sum over every matching table (level sets the grouping scope)."""
    where = ["catalog = %s", "sampled_at >= now() - (%s::int * interval '1 day')"]
    args: list[Any] = [catalog, days]
    if level in ("schema", "table"):
        where.append("schema_name = %s")
        args.append(schema)
    if level == "table":
        where.append("table_name = %s")
        args.append(table)
    sql = (
        f"SELECT sampled_at, {SERIES_COLS} FROM storage_growth_samples WHERE {' AND '.join(where)} "
        "GROUP BY sampled_at ORDER BY sampled_at"
    )
    return await db.fetch(sql, *args)


GROWTH_BASE = """
COALESCE(
  (SELECT s.total_bytes FROM storage_growth_samples s
    WHERE s.catalog = l.catalog AND s.schema_name = l.schema_name AND s.table_name = l.table_name
      AND s.sampled_at <= l.sampled_at - interval '7 days'
    ORDER BY s.sampled_at DESC LIMIT 1),
  (SELECT s.total_bytes FROM storage_growth_samples s
    WHERE s.catalog = l.catalog AND s.schema_name = l.schema_name AND s.table_name = l.table_name
      AND s.sampled_at < l.sampled_at
    ORDER BY s.sampled_at ASC LIMIT 1)
) AS base_bytes
"""

TOP_BASE_SQL = f"""
SELECT l.catalog, l.schema_name, l.table_name, l.sampled_at, l.total_bytes, l.file_count, l.record_count,
       l.snapshot_count, l.small_file_count, l.location, {GROWTH_BASE}
FROM storage_growth_latest l
"""


def _growth(total: int, base: int | None) -> int | None:
    return None if base is None else total - int(base)


def _top_item(r: dict[str, Any]) -> dict[str, Any]:
    total = _int(r["total_bytes"])
    base = r.get("base_bytes")
    growth = _growth(total, base)
    return {
        "catalog": r["catalog"],
        "schema": r["schema_name"],
        "table": r["table_name"],
        "fqn": f"{r['catalog']}.{r['schema_name']}.{r['table_name']}".lower(),
        "sampled_at": r["sampled_at"].isoformat() if hasattr(r["sampled_at"], "isoformat") else r["sampled_at"],
        "total_bytes": total,
        "file_count": _int(r["file_count"]),
        "record_count": _int(r["record_count"]),
        "snapshot_count": _int(r["snapshot_count"]),
        "small_file_count": _int(r["small_file_count"]),
        "small_file_ratio": (_int(r["small_file_count"]) / _int(r["file_count"])) if _int(r["file_count"]) else None,
        "location": r.get("location"),
        "growth_7d_bytes": growth,
    }


async def top(db: Any, by: str, limit: int) -> tuple[list[dict[str, Any]], int]:
    """Largest tables (by='bytes') or fastest growers (by='growth_7d', null growth last)."""
    order = (
        "total_bytes DESC"
        if by == "bytes"
        else "(x.total_bytes - x.base_bytes) DESC NULLS LAST, x.total_bytes DESC"
    )
    rows = await db.fetch(f"SELECT x.* FROM ({TOP_BASE_SQL}) x ORDER BY {order} LIMIT %s", limit)
    total_row = await db.fetchrow("SELECT count(*)::int AS n FROM storage_growth_latest")
    total = _int((total_row or {}).get("n"))
    return [_top_item(r) for r in rows], total


def series_point(r: dict[str, Any]) -> dict[str, Any]:
    at = r["sampled_at"]
    return {
        "sampled_at": at.isoformat() if hasattr(at, "isoformat") else at,
        "total_bytes": _int(r["total_bytes"]),
        "file_count": _int(r["file_count"]),
        "record_count": _int(r["record_count"]),
        "snapshot_count": _int(r["snapshot_count"]),
        "small_file_count": _int(r["small_file_count"]),
        "tables": _int(r["tables"]),
    }
