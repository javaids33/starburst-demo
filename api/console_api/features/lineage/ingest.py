"""Ingest: query_events rows -> lineage nodes/edges (idempotent under any replay order)."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

import sqlglot
from sqlglot import exp

from console_api.core import watermark

from .viewparse import RANK, parse_view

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


def _select_of(sql: str) -> exp.Expression | None:
    """The query body of a CTAS / INSERT ... SELECT / plain SELECT, or None when there is no SELECT to read."""
    tree = sqlglot.parse_one(sql, read="trino")
    if isinstance(tree, (exp.Create, exp.Insert)):
        tree = tree.expression
    return tree if isinstance(tree, exp.Query) else None


def sql_transforms(row: dict[str, Any], dst_cols: list[str]) -> dict[tuple[str, str, str], str]:
    """(src_table, src_col, dst_col) -> transform parsed from the query text. Trino's event carries only which
    columns feed which, so aggregates and functions need the SQL. Best effort: {} when the SQL cannot be parsed."""
    sql = row.get("sql")
    if not sql:
        return {}
    try:
        body = _select_of(sql)
        if body is None:
            return {}
        vl = parse_view(body.sql(dialect="trino"), row.get("catalog") or "", row.get("schema_name") or "", dst_cols)
    except Exception:  # noqa: BLE001 - unparsable SQL falls back to Trino's own classification
        return {}
    return {(t.lower(), c.lower(), d.lower()): tr for t, c, d, tr in vl.columns}


def merge_transform(base: str, parsed: str | None) -> str:
    """The more transforming of Trino's classification and the SQL's."""
    if parsed is None:
        return base
    return parsed if RANK[parsed] >= RANK[base] else base


def referenced_only(row: dict[str, Any], inputs: list[str], out: str | None) -> list[str]:
    """Objects the query referenced that Trino did not read physically: views it expanded (including managed-MV
    views over `<name>__vN` tables). `input_tables` alone loses these logical sources, so an MV built on other
    MVs, or a CREATE VIEW, would have no edge from what it names."""
    seen = set(inputs)
    return [t for t in dict.fromkeys(row.get("tables") or []) if t not in seen and t != out]


async def apply_row(db: Any, row: dict[str, Any]) -> bool:
    """Apply one completed query_events row. Returns True when it produced edges."""
    if row.get("state") not in (None, "FINISHED"):
        return False
    ts = _ts(row)
    qid = row.get("query_id") or ""
    out = row.get("output_table")
    inputs = [t for t in dict.fromkeys(row.get("input_tables") or [])]
    refs = referenced_only(row, inputs, out)
    if not out:
        if inputs or refs:
            await db.execute(TOUCH_READ, ts, inputs + refs)
        return False
    # a DDL that reads nothing (CREATE VIEW) defines a view edge; the view scanner keeps those current
    ref_type = "view" if not inputs and (row.get("query_type") or "").upper() == "DATA_DEFINITION" else "write"
    if ref_type == "view" and len(refs) > 1:
        # Trino lists every table a view expands to; keep only the direct sources, not bases reached via another view
        covered = await db.fetch(
            "SELECT DISTINCT src FROM lineage_edges WHERE edge_type = 'view' AND src = ANY(%s) AND dst = ANY(%s)",
            refs, refs,
        )
        hidden = {r["src"] for r in covered}
        refs = [t for t in refs if t not in hidden]
    srcs = [(t, "write") for t in inputs if t != out] + [(t, ref_type) for t in refs]
    async with db.transaction() as tx:
        await tx.execute(UPSERT_NODE, out, "table", ts, ts)
        await tx.execute(MARK_WRITE, ts, qid, out, ts)
        for s, etype in srcs:
            await tx.execute(UPSERT_NODE, s, "table", ts, ts)
            await tx.execute(INSERT_RUN, s, out, etype, qid)
            await tx.execute(UPSERT_EDGE, s, out, etype, ts, ts, s, out, etype, qid)
        cl = _jsonish(row.get("column_lineage")) or {}
        parsed = sql_transforms(row, [(c.get("column") or "").lower() for c in cl.get("columns") or []])
        for col in cl.get("columns") or []:
            dst_col = (col.get("column") or "").lower()
            sources = [s for s in (col.get("sources") or []) if s.get("table") and s.get("column")]
            if not dst_col or not sources:
                continue
            base = column_transform(sources)
            for s in sources:
                if s["table"] == out and s["column"] == dst_col:
                    continue
                transform = merge_transform(base, parsed.get((s["table"].lower(), s["column"].lower(), dst_col)))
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
