"""Pod freshness sampling and reads.

Per distinct pod_registry table (schema, table) the head is
    SELECT snapshot_id, committed_at FROM iceberg.<s>."<t>$snapshots" ORDER BY committed_at DESC LIMIT 1
A pod whose served snapshot differs from the head has lag_snapshots = commits after the served snapshot's
committed_at and lag_seconds = now - the first newer commit. A missing served snapshot (never loaded, or
expired from the history) is state 'unknown'. State: fresh below lagging_s, lagging from lagging_s, stale from stale_s.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from starkey_api.core.sqlsafe import meta_table, validate_ident
from starkey_api.core.tags import starkey_tags

log = logging.getLogger("starkey.pod_freshness")

FEATURE_ID = "pod_freshness"
CATALOG = "iceberg"
INTERNAL_SOURCE = "starkey-internal"
SAMPLE_INTERVAL_S = 30.0
RETENTION_DAYS = 7
HISTORY_LIMIT = 1000
DEFAULT_LAGGING_S = 60
DEFAULT_STALE_S = 600

_SNAP_COLS = "snapshot_id, committed_at, to_unixtime(committed_at)"


def classify(lag_snapshots: int | None, lag_seconds: float | None, lagging_s: int, stale_s: int) -> str:
    if lag_snapshots is None:
        return "unknown"
    if lag_snapshots == 0:
        return "fresh"
    secs = lag_seconds or 0.0
    if secs >= stale_s:
        return "stale"
    if secs >= lagging_s:
        return "lagging"
    return "fresh"


def compute_lag(
    served: int | None, snapshots: list[tuple[int, float]], now_ts: float
) -> tuple[int | None, float | None]:
    """(lag_snapshots, lag_seconds) given snapshots [(snapshot_id, committed_epoch)] newest first. None = unknown."""
    if served is None or not snapshots:
        return None, None
    if int(snapshots[0][0]) == int(served):
        return 0, 0.0
    served_ts = next((ts for sid, ts in snapshots if int(sid) == int(served)), None)
    if served_ts is None:
        return None, None
    newer = sorted(ts for _, ts in snapshots if ts > served_ts)
    if not newer:
        return 0, 0.0
    return len(newer), max(now_ts - newer[0], 0.0)


async def _rows(trino: Any, sql: str) -> list[list[Any]]:
    res = await trino.execute(
        sql, source=INTERNAL_SOURCE, client_tags=starkey_tags(FEATURE_ID, kind="sampler"), timeout_s=60.0
    )
    if res.error is not None:
        raise RuntimeError(res.error.message)
    return [list(r) for r in res.rows]


def _snap(row: list[Any]) -> tuple[int, float]:
    return int(row[0]), float(row[2])


async def get_thresholds(db: Any) -> tuple[int, int]:
    row = await db.fetchrow("SELECT lagging_s, stale_s FROM pod_freshness_settings WHERE id = 1")
    if not row:
        return DEFAULT_LAGGING_S, DEFAULT_STALE_S
    return int(row["lagging_s"]), int(row["stale_s"])


async def sample_all(ctx: Any, now: datetime | None = None) -> dict[str, Any]:
    """One sampler run. Returns {sampled, stored, skipped} or {error}."""
    registry = ctx.registry.get("service", "pod_registry")
    if registry is None:
        return {"error": "pod_registry unavailable"}
    if ctx.trino is None:
        return {"error": "trino client unavailable"}
    now = now or datetime.now(UTC)
    now_ts = now.timestamp()
    lagging_s, stale_s = await get_thresholds(ctx.db)
    tables = await registry.list_tables()

    heads: dict[tuple[str, str], tuple[int, float] | None] = {}
    histories: dict[tuple[str, str], list[tuple[int, float]]] = {}
    skipped = 0
    out: list[tuple[Any, ...]] = []
    for t in tables:
        key = (str(t["schema"]), str(t["table"]))
        try:
            validate_ident(key[0])
            validate_ident(key[1])
        except ValueError:
            skipped += 1
            continue
        if key not in heads:
            ref = meta_table(CATALOG, key[0], key[1], "snapshots")
            try:
                rows = await _rows(ctx.trino, f"SELECT {_SNAP_COLS} FROM {ref} ORDER BY committed_at DESC LIMIT 1")
                heads[key] = _snap(rows[0]) if rows else None
            except Exception as e:
                log.warning("head of %s.%s failed: %s", key[0], key[1], e)
                heads[key] = None
                skipped += 1
                continue
        head = heads[key]
        if head is None:
            if key not in histories:  # table unreadable or empty: record nothing new
                skipped += 1
            continue
        served = t.get("served_snapshot_id")
        snaps = [head]
        if served is not None and int(served) != head[0]:
            if key not in histories:
                ref = meta_table(CATALOG, key[0], key[1], "snapshots")
                try:
                    rows = await _rows(
                        ctx.trino, f"SELECT {_SNAP_COLS} FROM {ref} ORDER BY committed_at DESC LIMIT {HISTORY_LIMIT}"
                    )
                    histories[key] = [_snap(r) for r in rows]
                except Exception as e:
                    log.warning("history of %s.%s failed: %s", key[0], key[1], e)
                    skipped += 1
                    continue
            snaps = histories[key]
        lag_n, lag_s = compute_lag(None if served is None else int(served), snaps, now_ts)
        state = classify(lag_n, lag_s, lagging_s, stale_s)
        out.append(
            (t["pod_id"], key[0], key[1], head[0], served, lag_n, lag_s, state, now)
        )
    if out:
        await ctx.db.executemany(
            "INSERT INTO pod_freshness_samples (pod_id, schema_name, table_name, head_snapshot_id, "
            "served_snapshot_id, lag_snapshots, lag_seconds, state, sampled_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            out,
        )
    return {"sampled": len(tables), "stored": len(out), "skipped": skipped}


async def prune(db: Any, retention_days: int = RETENTION_DAYS) -> int:
    return await db.execute(
        "DELETE FROM pod_freshness_samples WHERE sampled_at < now() - (%s::int * interval '1 day')", retention_days
    )


class PodFreshnessService:
    """Registered as service 'pod_freshness'."""

    def __init__(self, ctx: Any, now: Callable[[], datetime] | None = None):
        self.ctx = ctx
        self._now = now or (lambda: datetime.now(UTC))

    async def current(self, pod_id: str | None = None) -> list[dict[str, Any]]:
        """Latest sample per (pod, table); all pods when pod_id is None."""
        where, args = ("WHERE pod_id = %s", [pod_id]) if pod_id else ("", [])
        rows = await self.ctx.db.fetch(
            "SELECT DISTINCT ON (pod_id, schema_name, table_name) pod_id, schema_name AS schema, "
            "table_name AS table, head_snapshot_id, served_snapshot_id, lag_snapshots, lag_seconds, state, sampled_at "
            f"FROM pod_freshness_samples {where} "
            "ORDER BY pod_id, schema_name, table_name, sampled_at DESC",
            *args,
        )
        return [dict(r) for r in rows]

    async def history(self, pod_id: str, table: str | None = None, limit: int = 1000) -> list[dict[str, Any]]:
        where = ["pod_id = %s"]
        args: list[Any] = [pod_id]
        if table:
            if "." in table:
                schema, _, name = table.partition(".")
                where += ["schema_name = %s", "table_name = %s"]
                args += [schema, name]
            else:
                where.append("table_name = %s")
                args.append(table)
        args.append(limit)
        rows = await self.ctx.db.fetch(
            "SELECT pod_id, schema_name AS schema, table_name AS table, head_snapshot_id, served_snapshot_id, "
            "lag_snapshots, lag_seconds, state, sampled_at FROM pod_freshness_samples "
            f"WHERE {' AND '.join(where)} ORDER BY sampled_at ASC, schema_name, table_name LIMIT %s",
            *args,
        )
        return [dict(r) for r in rows]
