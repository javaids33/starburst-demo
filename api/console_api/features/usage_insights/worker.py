"""Incremental miner: query_events (watermark consumer 'usage_insights') -> usage_insights_facts."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from console_api.core import watermark
from console_api.core.sqlsafe import fqn as make_fqn
from console_api.core.sqlsafe import split_fqn

from .extract import Mined, mine

log = logging.getLogger("console.usage_insights")

CONSUMER = "usage_insights"
BATCH = 500
POLL_S = 15.0
RETENTION_DAYS = 120
SKIP_CATALOGS = {"system", "jmx"}
RAW_MAX = 1000

# key -> [queries, last_seen, example, example_raw]
Key = tuple[str, str, str, str, str, str, tuple[str, ...]]
Agg = dict[Key, list[Any]]

UPSERT = (
    "INSERT INTO usage_insights_facts (kind, fqn, partner, pkey, inputs_key, input_tables, user_name, queries, "
    "last_seen, example, example_raw) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
    "ON CONFLICT (kind, fqn, partner, pkey, inputs_key, user_name) DO UPDATE SET "
    "queries = usage_insights_facts.queries + EXCLUDED.queries, "
    "last_seen = GREATEST(usage_insights_facts.last_seen, EXCLUDED.last_seen), "
    "example = COALESCE(usage_insights_facts.example, EXCLUDED.example), "
    "example_raw = COALESCE(usage_insights_facts.example_raw, EXCLUDED.example_raw)"
)


def canon(f: str) -> str | None:
    """Canonical 3-part fqn of a query_events table name, or None for system/odd names."""
    try:
        parts = split_fqn(f)
    except Exception:
        return None
    if len(parts) != 3 or parts[0] in SKIP_CATALOGS or parts[1] == "information_schema":
        return None
    return make_fqn(*parts)


def row_inputs(row: dict[str, Any]) -> list[str]:
    raw = list(row.get("input_tables") or []) or list(row.get("tables") or [])
    return sorted({c for c in (canon(x) for x in raw) if c})


def tool_of(row: dict[str, Any]) -> str:
    return (str(row.get("source") or "").strip().lower() or "unknown")[:64]


def row_facts(row: dict[str, Any], mined: Mined | None) -> list[tuple[str, str, str, str, str | None, str | None]]:
    """(kind, fqn, partner, pkey, example, example_raw) facts of one finished query."""
    # Physical inputs plus the tables named in the SQL: a view only appears in the latter, and the tool facts
    # drive both the table summary and "tables I have read" (RBAC), so views must get them too.
    inputs = _inputs_of(row, mined)
    out: list[tuple[str, str, str, str, str | None, str | None]] = []
    tool = tool_of(row)
    for t in inputs:
        out.append(("tool", t, "", tool, None, None))
    if mined is None or not mined.ok:
        return out
    raw = (row.get("sql") or "")[:RAW_MAX]
    for f in sorted(mined.tables):
        if canon(f) is None:
            continue
        out.append(("shape", f, "", mined.fingerprint, mined.masked_sql, raw))
    for a, b, cond in mined.joins:
        if canon(a) and canon(b):
            out.append(("join", a, b, cond, None, None))
    for f, col, pred in mined.filters:
        if canon(f):
            out.append(("filter", f, col, pred, None, None))
    for f, col in mined.columns:
        if canon(f):
            out.append(("column", f, "", col, None, None))
    return out


def _inputs_of(row: dict[str, Any], mined: Mined | None) -> tuple[str, ...]:
    s = set(row_inputs(row))
    if mined is not None and mined.ok:
        s |= {t for t in mined.tables if canon(t)}
    return tuple(sorted(s))


def aggregate(rows: list[dict[str, Any]]) -> Agg:
    """CPU-bound: parse and fold a batch of completed queries (run in a thread)."""
    agg: Agg = {}
    for r in rows:
        if (r.get("state") or "FINISHED") != "FINISHED" or not r.get("user_name"):
            continue
        sql = r.get("sql")
        if not sql:
            continue
        mined = mine(sql, r.get("catalog"), r.get("schema_name"))
        inputs = _inputs_of(r, mined)
        if not inputs:
            continue
        seen = r.get("end_time") or datetime.now(UTC)
        user = str(r["user_name"])
        for kind, f, partner, pkey, ex, raw in row_facts(r, mined):
            k: Key = (kind, f, partner, pkey, user, hashlib.sha1("|".join(inputs).encode()).hexdigest()[:16], inputs)
            cur = agg.get(k)
            if cur is None:
                agg[k] = [1, seen, ex, raw]
            else:
                cur[0] += 1
                if seen > cur[1]:
                    cur[1] = seen
    return agg


async def write(tx: Any, agg: Agg) -> None:
    await tx.executemany(
        UPSERT,
        [
            (kind, f, partner, pkey, ikey, list(inputs), user, v[0], v[1], v[2], v[3])
            for (kind, f, partner, pkey, user, ikey, inputs), v in agg.items()
        ],
    )


async def ingest_once(ctx: Any, limit: int = BATCH) -> int:
    """One watermark batch. The facts and the watermark commit together, so a crash never double counts."""
    async with watermark.batch(ctx, CONSUMER, limit=limit) as rows:
        if rows:
            agg = await asyncio.to_thread(aggregate, rows)
            top = max(int(r["completed_seq"]) for r in rows)
            async with ctx.db.transaction() as tx:
                if agg:
                    await write(tx, agg)
                await tx.execute(
                    "INSERT INTO core_watermarks (consumer, value, updated_at) VALUES (%s, %s, now()) "
                    "ON CONFLICT (consumer) DO UPDATE SET value = GREATEST(core_watermarks.value, EXCLUDED.value), "
                    "updated_at = now()",
                    CONSUMER, top,
                )
    return len(rows)


async def prune(ctx: Any, days: int = RETENTION_DAYS) -> None:
    await ctx.db.execute("DELETE FROM usage_insights_facts WHERE last_seen < now() - make_interval(days => %s)", days)


async def run(ctx: Any) -> None:
    last_prune = 0.0
    stats: dict[str, int] = defaultdict(int)
    while True:
        try:
            while True:
                n = await ingest_once(ctx)
                stats["rows"] += n
                if n < BATCH:
                    break
            if time.monotonic() - last_prune > 3600:
                await prune(ctx)
                last_prune = time.monotonic()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("usage_insights ingest failed")
        await asyncio.sleep(POLL_S)
