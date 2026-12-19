"""Core logic: intersect query reads with sensitive columns, classify client tools, backfill history."""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from console_api.core import watermark

log = logging.getLogger("console.gov_sensitive_reads")

CONSUMER = "gov_sensitive_reads"
BATCH = 200
DEFAULT_TOOL = "other"

INSERT_READ = (
    "INSERT INTO gov_sensitive_reads_reads (query_id, ts, user_name, principal, source, user_agent, client_tags, "
    "client_info, tool, fqn, column_name, sensitivity, rows_read, rows_approx, query_type, state) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
    "ON CONFLICT (query_id, fqn, column_name) DO NOTHING"
)


# ------------------------------------------------------------------ settings and rules


async def include_failed(db: Any) -> bool:
    v = await db.fetchval("SELECT value FROM gov_sensitive_reads_settings WHERE key = 'include_failed'")
    return str(v or "").lower() in ("1", "true", "yes", "on")


async def load_rules(db: Any) -> list[dict[str, Any]]:
    return await db.fetch("SELECT id, field, pattern, tool_name FROM gov_sensitive_reads_client_rules ORDER BY id")


def _match(pattern: str, value: str) -> bool:
    try:
        return re.search(pattern, value, re.IGNORECASE) is not None
    except re.error:
        return pattern.lower() in value.lower()


def classify_tool(
    rules: list[dict[str, Any]], source: str | None, user_agent: str | None, client_tags: list[str] | None
) -> str:
    """First matching rule (by id) wins; no match -> 'other'."""
    for r in rules:
        field, pat = r["field"], r["pattern"]
        if field == "source":
            hit = bool(source) and _match(pat, source or "")
        elif field == "user_agent":
            hit = bool(user_agent) and _match(pat, user_agent or "")
        else:
            hit = any(_match(pat, t) for t in (client_tags or []))
        if hit:
            return r["tool_name"]
    return DEFAULT_TOOL


async def reapply_tools(db: Any) -> int:
    """Recompute `tool` on stored reads after the client rules changed."""
    rules = await load_rules(db)
    combos = await db.fetch(
        "SELECT DISTINCT source, user_agent, client_tags, tool FROM gov_sensitive_reads_reads"
    )
    changed = 0
    for c in combos:
        tool = classify_tool(rules, c["source"], c["user_agent"], list(c["client_tags"] or []))
        if tool != c["tool"]:
            changed += await db.execute(
                "UPDATE gov_sensitive_reads_reads SET tool = %s WHERE source IS NOT DISTINCT FROM %s "
                "AND user_agent IS NOT DISTINCT FROM %s AND client_tags = %s AND tool IS DISTINCT FROM %s",
                tool, c["source"], c["user_agent"], list(c["client_tags"] or []), tool,
            )
    return changed


# ------------------------------------------------------------------ sensitivity lookup


class Sensitive:
    """In-memory snapshot of gov_tags_sensitive_columns: {table_fqn: {column | '*': sensitivity}}."""

    def __init__(self, rows: list[dict[str, Any]]):
        self.by_table: dict[str, dict[str, str]] = defaultdict(dict)
        for r in rows:
            fqn = str(r["fqn"]).lower()
            col = str(r["column_name"]).lower()
            table = fqn if col == "*" else fqn.rsplit(".", 1)[0]
            self.by_table[table][col] = r["sensitivity"]

    def __bool__(self) -> bool:
        return bool(self.by_table)

    def lookup(self, table: str, column: str) -> str | None:
        t = self.by_table.get(table)
        if not t:
            return None
        return t.get(column) or t.get("*")


async def load_sensitive(db: Any) -> Sensitive:
    pub = getattr(db, "public_schema", "console_public")
    rows = await db.fetch(f'SELECT fqn, column_name, sensitivity FROM "{pub}".gov_tags_sensitive_columns')
    return Sensitive(rows)


def _column_names(columns: Any) -> list[str]:
    out: list[str] = []
    for c in columns or []:
        name = c if isinstance(c, str) else (c.get("name") or c.get("columnName") if isinstance(c, dict) else None)
        if name:
            out.append(str(name).lower())
    return out


def _split_col(fqn_col: str) -> tuple[str, str]:
    table, _, col = fqn_col.rpartition(".")
    return table, col


# ------------------------------------------------------------------ row processing


async def _upstream(lineage: Any, cache: dict[str, list[str]], table: str, col: str) -> list[str]:
    key = f"{table}.{col}"
    if key not in cache:
        found: list[str] = []
        if lineage is not None:
            try:
                found = [u["fqn"] for u in await lineage.column_upstream(key)]
            except Exception:  # noqa: BLE001 - lineage is optional enrichment
                log.debug("column_upstream failed for %s", key, exc_info=True)
        cache[key] = found
    return cache[key]


async def sensitive_hits(
    row: dict[str, Any], sens: Sensitive, lineage: Any, cache: dict[str, list[str]]
) -> list[tuple[str, str, str, int | None, bool]]:
    """-> [(fqn, column, sensitivity, rows_read, rows_approx)] for one query row (deduped)."""
    inputs = row.get("io_inputs") or []
    hits: dict[tuple[str, str], tuple[str, int | None, bool]] = {}
    for inp in inputs:
        table = str(inp.get("fqn") or "").lower()
        if not table:
            continue
        rows_read = inp.get("physicalInputRows")
        approx = False
        if rows_read is None and len(inputs) == 1 and row.get("physical_input_rows") is not None:
            rows_read, approx = row.get("physical_input_rows"), True
        for col in _column_names(inp.get("columns")):
            direct = sens.lookup(table, col)
            if direct:
                hits.setdefault((table, col), (direct, rows_read, approx))
                continue
            if not sens:
                continue
            for up in await _upstream(lineage, cache, table, col):
                ut, uc = _split_col(up)
                s = sens.lookup(ut, uc)
                if s:
                    hits.setdefault((ut, uc), (s, rows_read, approx))
    return [(t, c, s, rr, ap) for (t, c), (s, rr, ap) in hits.items()]


async def process_rows(
    ctx: Any, rows: list[dict[str, Any]], *, failed_too: bool | None = None
) -> int:
    """Record sensitive reads for query_events rows. Idempotent. Returns number of rows inserted."""
    db = ctx.db
    if failed_too is None:
        failed_too = await include_failed(db)
    states = {"FINISHED", "FAILED"} if failed_too else {"FINISHED"}
    todo = [r for r in rows if r.get("state") in states and r.get("io_inputs")]
    if not todo:
        return 0
    sens = await load_sensitive(db)
    if not sens:
        return 0
    rules = await load_rules(db)
    lineage = ctx.registry.service("lineage")
    cache: dict[str, list[str]] = {}
    inserted = 0
    for r in todo:
        hits = await sensitive_hits(r, sens, lineage, cache)
        if not hits:
            continue
        tool = classify_tool(rules, r.get("source"), r.get("user_agent"), r.get("client_tags"))
        ts = r.get("end_time") or r.get("received_at") or datetime.now(UTC)
        for table, col, sensitivity, rows_read, approx in hits:
            inserted += await db.execute(
                INSERT_READ,
                r["query_id"], ts, r.get("user_name"), r.get("principal"), r.get("source"), r.get("user_agent"),
                list(r.get("client_tags") or []), r.get("client_info"), tool, table, col, sensitivity,
                rows_read, approx, r.get("query_type"), r.get("state"),
            )
    return inserted


async def process_batch(ctx: Any, limit: int = BATCH) -> tuple[int, int]:
    """One watermark batch -> (rows scanned, reads inserted)."""
    failed_too = await include_failed(ctx.db)
    async with watermark.batch(ctx, CONSUMER, limit=limit) as rows:
        n = await process_rows(ctx, rows, failed_too=failed_too)
        return len(rows), n


async def backfill(ctx: Any, fqn: str | None = None, days: int = 30) -> dict[str, int]:
    """Rescan history (non-internal) from the last `days`, optionally only queries reading `fqn` (or below it)."""
    since = datetime.now(UTC) - timedelta(days=max(1, days))
    failed_too = await include_failed(ctx.db)
    states = ["FINISHED", "FAILED"] if failed_too else ["FINISHED"]
    scanned = inserted = 0
    last_seq = 0
    while True:
        args: list[Any] = [since, states, last_seq]
        extra = ""
        if fqn:
            extra = " AND EXISTS (SELECT 1 FROM unnest(e.input_tables) t WHERE t = %s OR t LIKE %s)"
            args += [fqn.lower(), fqn.lower() + ".%"]
        args.append(BATCH)
        rows = await ctx.db.fetch(
            "SELECT e.* FROM query_events_completed e WHERE NOT e.internal AND e.io_inputs IS NOT NULL "
            "AND COALESCE(e.end_time, e.received_at) >= %s AND e.state = ANY(%s) AND e.completed_seq > %s"
            f"{extra} ORDER BY e.completed_seq LIMIT %s",
            *args,
        )
        if not rows:
            break
        scanned += len(rows)
        inserted += await process_rows(ctx, rows, failed_too=failed_too)
        last_seq = max(int(r["completed_seq"]) for r in rows)
        if len(rows) < BATCH:
            break
    return {"scanned": scanned, "inserted": inserted}
