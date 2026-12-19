"""Ingest: query_events rows -> lineage nodes/edges (idempotent under any replay order)."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from console_api.core import watermark

log = logging.getLogger("console.lineage")

CONSUMER = "lineage"

UPSERT_NODE = (
    "INSERT INTO lineage_nodes (id, kind, first_seen, last_seen) VALUES (%s, %s, %s, %s) "
    "ON CONFLICT (id) DO UPDATE SET last_seen = GREATEST(lineage_nodes.last_seen, EXCLUDED.last_seen), "
    "first_seen = LEAST(lineage_nodes.first_seen, EXCLUDED.first_seen), "
    "kind = CASE WHEN EXCLUDED.kind IN ('view', 'mv') THEN EXCLUDED.kind ELSE lineage_nodes.kind END"
)
MARK_WRITE = (
    "UPDATE lineage_nodes SET last_write_at = %s, last_write_query_id = %s "
    "WHERE id = %s AND (last_write_at IS NULL OR last_write_at <= %s)"
)
INSERT_RUN = (
    "INSERT INTO lineage_edge_runs (src, dst, edge_type, query_id) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING"
)
UPSERT_EDGE = (
    "INSERT INTO lineage_edges (src, dst, edge_type, first_seen, last_seen, run_count, last_query_id, stale) "
    "VALUES (%s, %s, %s, %s, %s, "
    "(SELECT count(*) FROM lineage_edge_runs r WHERE r.src = %s AND r.dst = %s AND r.edge_type = %s), %s, false) "
    "ON CONFLICT (src, dst, edge_type) DO UPDATE SET "
    "run_count = (SELECT count(*) FROM lineage_edge_runs r WHERE r.src = EXCLUDED.src AND r.dst = EXCLUDED.dst "
    "AND r.edge_type = EXCLUDED.edge_type), "
    "first_seen = LEAST(lineage_edges.first_seen, EXCLUDED.first_seen), "
    "last_query_id = CASE WHEN EXCLUDED.last_seen >= lineage_edges.last_seen THEN EXCLUDED.last_query_id "
    "ELSE lineage_edges.last_query_id END, "
    "last_seen = GREATEST(lineage_edges.last_seen, EXCLUDED.last_seen), stale = false"
)
UPSERT_COLUMN_EDGE = (
    "INSERT INTO lineage_column_edges (src_table, src_col, dst_table, dst_col, edge_type, transform, last_seen) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s) "
    "ON CONFLICT (src_table, src_col, dst_table, dst_col) DO UPDATE SET "
    "transform = CASE WHEN EXCLUDED.last_seen >= lineage_column_edges.last_seen THEN EXCLUDED.transform "
    "ELSE lineage_column_edges.transform END, "
    "edge_type = CASE WHEN EXCLUDED.last_seen >= lineage_column_edges.last_seen THEN EXCLUDED.edge_type "
    "ELSE lineage_column_edges.edge_type END, "
    "last_seen = GREATEST(lineage_column_edges.last_seen, EXCLUDED.last_seen)"
)
TOUCH_READ = "UPDATE lineage_nodes SET last_seen = GREATEST(last_seen, %s) WHERE id = ANY(%s)"


def _ts(row: dict[str, Any]) -> datetime:
    for k in ("end_time", "create_time", "received_at"):
        v = row.get(k)
        if isinstance(v, datetime):
            return v if v.tzinfo else v.replace(tzinfo=UTC)
    return datetime.now(UTC)


def _jsonish(v: Any) -> Any:
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return None
    return v


def column_transform(sources: list[dict[str, Any]]) -> str:
    """Trino column lineage carries no expression, so a single source column is a passthrough and a
    multi-source column is derived."""
    return "passthrough" if len(sources) == 1 else "derived"


async def apply_row(db: Any, row: dict[str, Any]) -> bool:
    """Apply one completed query_events row. Returns True when it produced edges."""
    if row.get("state") not in (None, "FINISHED"):
        return False
    ts = _ts(row)
    qid = row.get("query_id") or ""
    out = row.get("output_table")
    inputs = [t for t in dict.fromkeys(row.get("input_tables") or [])]
    if not out:
        if inputs:
            await db.execute(TOUCH_READ, ts, inputs)
        return False
    srcs = [t for t in inputs if t != out]
    async with db.transaction() as tx:
        await tx.execute(UPSERT_NODE, out, "table", ts, ts)
        await tx.execute(MARK_WRITE, ts, qid, out, ts)
        for s in srcs:
            await tx.execute(UPSERT_NODE, s, "table", ts, ts)
            await tx.execute(INSERT_RUN, s, out, "write", qid)
            await tx.execute(UPSERT_EDGE, s, out, "write", ts, ts, s, out, "write", qid)
        cl = _jsonish(row.get("column_lineage")) or {}
        for col in cl.get("columns") or []:
            dst_col = (col.get("column") or "").lower()
            sources = [s for s in (col.get("sources") or []) if s.get("table") and s.get("column")]
            if not dst_col or not sources:
                continue
            transform = column_transform(sources)
            for s in sources:
                if s["table"] == out and s["column"] == dst_col:
                    continue
                await tx.execute(UPSERT_COLUMN_EDGE, s["table"], s["column"], out, dst_col, "write", transform, ts)
    return bool(srcs)


async def process_batch(ctx: Any, limit: int = 500) -> int:
    """One watermark batch; returns the number of rows read (0 = caught up)."""
    n = 0
    async with watermark.batch(ctx, CONSUMER, limit=limit) as rows:
        for r in rows:
            await apply_row(ctx.db, r)
        n = len(rows)
    return n


async def drain(ctx: Any, limit: int = 500, max_batches: int = 100) -> int:
    total = 0
    for _ in range(max_batches):
        n = await process_batch(ctx, limit)
        total += n
        if n < limit:
            break
    return total
