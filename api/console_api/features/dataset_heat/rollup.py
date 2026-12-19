"""query_events -> dataset_heat_daily. Pure aggregation plus the idempotent upsert."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from typing import Any

SKIP_CATALOGS = frozenset({"system", "jmx"})
PHYSICAL_RE = re.compile(r"^(?P<view>.+)__v\d+$")

UPSERT_SQL = (
    "INSERT INTO dataset_heat_daily (fqn, day, user_name, tool, reads, writes, last_read_at, last_write_at, last_seq) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
    "ON CONFLICT (fqn, day, user_name, tool) DO UPDATE SET "
    "reads = dataset_heat_daily.reads + EXCLUDED.reads, writes = dataset_heat_daily.writes + EXCLUDED.writes, "
    "last_read_at = GREATEST(dataset_heat_daily.last_read_at, EXCLUDED.last_read_at), "
    "last_write_at = GREATEST(dataset_heat_daily.last_write_at, EXCLUDED.last_write_at), "
    "last_seq = EXCLUDED.last_seq "
    "WHERE dataset_heat_daily.last_seq < %s"
)


def norm_fqn(raw: str | None, mv_fqns: set[str] | None = None) -> str | None:
    """Canonical `catalog.schema.table`, or None for anything else (system tables, odd names).

    A managed MV's physical version `mv__vN` folds into the MV's own fqn."""
    if not raw or '"' in raw:
        return None
    s = raw.strip().lower().split("$", 1)[0]
    parts = s.split(".")
    if len(parts) != 3 or not all(parts):
        return None
    if parts[0] in SKIP_CATALOGS or parts[1] == "information_schema":
        return None
    if mv_fqns:
        m = PHYSICAL_RE.match(s)
        if m and m.group("view") in mv_fqns:
            return m.group("view")
    return s


def tool_of(row: dict[str, Any]) -> str:
    src = (row.get("source") or "").strip().lower()
    if not src:
        ua = (row.get("user_agent") or "").strip().lower()
        src = ua.split("/", 1)[0].split(" ", 1)[0] if ua else ""
    if src.startswith("console-"):
        return "console"
    return src.split("/", 1)[0][:60] or "unknown"


def _when(row: dict[str, Any]) -> datetime:
    ts = row.get("end_time") or row.get("create_time") or row.get("received_at") or datetime.now(UTC)
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def aggregate(rows: list[dict[str, Any]], mv_fqns: set[str] | None = None) -> list[dict[str, Any]]:
    """Group one batch of completed query events by (fqn, day, user, tool)."""
    out: dict[tuple[str, date, str, str], dict[str, Any]] = {}

    def cell(f: str, ts: datetime, user: str, tool: str, seq: int) -> dict[str, Any]:
        key = (f, ts.astimezone(UTC).date(), user, tool)
        c = out.get(key)
        if c is None:
            c = out[key] = {"fqn": f, "day": key[1], "user": user, "tool": tool, "reads": 0, "writes": 0,
                            "last_read_at": None, "last_write_at": None, "min_seq": seq, "max_seq": seq}
        c["min_seq"] = min(c["min_seq"], seq)
        c["max_seq"] = max(c["max_seq"], seq)
        return c

    for r in rows:
        ts = _when(r)
        user = (r.get("user_name") or "unknown").strip() or "unknown"
        tool = tool_of(r)
        seq = int(r.get("completed_seq") or 0)
        # input_tables holds only physical inputs; views appear only in `tables`, so read both (a view that is
        # queried every day must not be rated dormant and offered as safe to delete)
        raw = [*(r.get("input_tables") or []), *(r.get("tables") or [])]
        reads = {f for f in (norm_fqn(t, mv_fqns) for t in raw) if f}
        for f in reads:
            c = cell(f, ts, user, tool, seq)
            c["reads"] += 1
            if c["last_read_at"] is None or ts > c["last_read_at"]:
                c["last_read_at"] = ts
        target = norm_fqn(r.get("output_table"), mv_fqns)
        if target and (r.get("state") or "").upper() == "FINISHED":
            c = cell(target, ts, user, tool, seq)
            c["writes"] += 1
            if c["last_write_at"] is None or ts > c["last_write_at"]:
                c["last_write_at"] = ts
    return list(out.values())


async def store(db: Any, cells: list[dict[str, Any]]) -> None:
    """Idempotent: a cell whose batch was already applied (min_seq <= stored last_seq) is skipped."""
    if not cells:
        return
    await db.executemany(
        UPSERT_SQL,
        [(c["fqn"], c["day"], c["user"], c["tool"], c["reads"], c["writes"], c["last_read_at"], c["last_write_at"],
          c["max_seq"], c["min_seq"]) for c in cells],
    )
