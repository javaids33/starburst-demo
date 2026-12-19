"""Trino sampling, sample storage and reads for cluster_overview.

Sources (verified on Trino 484):
- REST /v1/info (version, uptime as a Trino duration string, environment, coordinator)
- REST /v1/status (heapUsed, heapAvailable, processCpuLoad)
- system.runtime.queries (counts by state, live query list)
- system.runtime.nodes (active node count, node list); /v1/node is 404 on 484
- jmx.current."trino.execution:name=querymanager" one-minute counters (never count(*) on jmx)
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any

from console_api.core.sqlsafe import sql_literal
from console_api.core.tags import console_tags

log = logging.getLogger("console.cluster_overview")

FEATURE_ID = "cluster_overview"
SAMPLE_INTERVAL_S = 15
RETENTION_DAYS = 7
MAX_HISTORY_MINUTES = RETENTION_DAYS * 24 * 60
QUERY_ID_RE = re.compile(r"^[A-Za-z0-9_]+$")

RUNNING_STATES = ("RUNNING",)
QUEUED_STATES = ("QUEUED", "WAITING_FOR_RESOURCES", "DISPATCHING")
BLOCKED_STATES = ("BLOCKED",)
LIVE_EXCLUDED_SOURCES = ("console-internal", f"console-{FEATURE_ID}")
LIVE_STATES = ("RUNNING", "QUEUED", "PLANNING", "STARTING", "FINISHING", "WAITING_FOR_RESOURCES", "DISPATCHING")

SAMPLE_COLUMNS = (
    "ts",
    "active_nodes",
    "running",
    "queued",
    "blocked",
    "failed_1m",
    "finished_1m",
    "heap_used_bytes",
    "heap_max_bytes",
    "cpu_load",
    "up",
)

_DURATION_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(ns|us|ms|s|m|h|d)\s*$")
_DURATION_UNIT_S = {"ns": 1e-9, "us": 1e-6, "ms": 1e-3, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}


def parse_trino_duration(value: Any) -> float | None:
    """Trino prints durations like '10.65m' or '500.00ms'. Returns seconds, or None when unparseable."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = _DURATION_RE.match(str(value))
    if not m:
        return None
    return float(m.group(1)) * _DURATION_UNIT_S[m.group(2)]


def valid_query_id(query_id: str) -> bool:
    return bool(QUERY_ID_RE.match(query_id or ""))


def _state_list(states: tuple[str, ...]) -> str:
    return ", ".join(sql_literal(s) for s in states)


def state_counts_sql() -> str:
    return "SELECT state, count(*) AS n FROM system.runtime.queries GROUP BY 1"


def live_queries_sql() -> str:
    # Trino Console's own probes (the sampler, crawls) and this feature's own reads and kills are not user queries,
    # so they are left out of the list.
    excluded = ", ".join(sql_literal(s) for s in LIVE_EXCLUDED_SOURCES)
    return (
        'SELECT query_id, state, "user", source, query, resource_group_id, queued_time_ms, '
        "analysis_time_ms, planning_time_ms, created, started "
        "FROM system.runtime.queries "
        f"WHERE state IN ({_state_list(LIVE_STATES)}) "
        f"AND (source IS NULL OR source NOT IN ({excluded})) "
        "ORDER BY created DESC LIMIT 500"
    )


NODES_SQL = (
    "SELECT node_id, http_uri, node_version, coordinator, state "
    "FROM system.runtime.nodes ORDER BY coordinator DESC, node_id"
)
ACTIVE_NODES_SQL = "SELECT count(*) FROM system.runtime.nodes WHERE state = 'active'"
JMX_SQL = (
    'SELECT "failedqueries.oneminute.count", "completedqueries.oneminute.count" '
    'FROM jmx.current."trino.execution:name=querymanager"'
)


class TrinoUnavailable(RuntimeError):
    pass


async def trino_rows(
    trino: Any,
    sql: str,
    *,
    source: str = "console-internal",
    user: str | None = None,
    client_tags: list[str] | None = None,
) -> list[list[Any]]:
    """Run SQL through core.trino and return its rows, raising TrinoUnavailable on any failure."""
    if trino is None:
        raise TrinoUnavailable("trino client is not available")
    try:
        res = await trino.execute(sql, user=user, source=source, client_tags=client_tags)
    except Exception as e:  # network, timeout, protocol
        raise TrinoUnavailable(str(e) or e.__class__.__name__) from e
    if res.error is not None:
        raise TrinoUnavailable(res.error.message)
    return [list(r) for r in res.rows]


async def trino_rest(trino: Any, path: str) -> Any:
    if trino is None:
        raise TrinoUnavailable("trino client is not available")
    try:
        return await trino.rest_get(path)
    except Exception as e:
        raise TrinoUnavailable(str(e) or e.__class__.__name__) from e


def _int(v: Any) -> int | None:
    return None if v is None else int(round(float(v)))


async def collect_sample(trino: Any, now: datetime | None = None) -> dict[str, Any]:
    """One sample of cluster health. Any Trino failure yields up=False and active_nodes=0."""
    ts = now or datetime.now(UTC)
    tags = console_tags(FEATURE_ID, kind="sampler")
    try:
        status = await trino_rest(trino, "/v1/status")
        counts = await trino_rows(trino, state_counts_sql(), client_tags=tags)
        active = await trino_rows(trino, ACTIVE_NODES_SQL, client_tags=tags)
        jmx = await trino_rows(trino, JMX_SQL, client_tags=tags)
    except TrinoUnavailable as e:
        log.warning("cluster sample failed: %s", e)
        return {
            "ts": ts,
            "active_nodes": 0,
            "running": None,
            "queued": None,
            "blocked": None,
            "failed_1m": None,
            "finished_1m": None,
            "heap_used_bytes": None,
            "heap_max_bytes": None,
            "cpu_load": None,
            "up": False,
        }
    by_state: dict[str, int] = {}
    for state, n in counts:
        by_state[str(state)] = int(n)
    jmx_row = jmx[0] if jmx else [None, None]
    cpu = (status or {}).get("processCpuLoad")
    return {
        "ts": ts,
        "active_nodes": int(active[0][0]) if active else 0,
        "running": sum(by_state.get(s, 0) for s in RUNNING_STATES),
        "queued": sum(by_state.get(s, 0) for s in QUEUED_STATES),
        "blocked": sum(by_state.get(s, 0) for s in BLOCKED_STATES),
        "failed_1m": _int(jmx_row[0]),
        "finished_1m": _int(jmx_row[1]),
        "heap_used_bytes": _int((status or {}).get("heapUsed")),
        "heap_max_bytes": _int((status or {}).get("heapAvailable")),
        "cpu_load": float(cpu) if cpu is not None else None,
        "up": True,
    }


async def store_sample(db: Any, sample: dict[str, Any]) -> None:
    cols = ", ".join(SAMPLE_COLUMNS)
    marks = ", ".join(["%s"] * len(SAMPLE_COLUMNS))
    await db.execute(
        f"INSERT INTO cluster_overview_samples ({cols}) VALUES ({marks}) ON CONFLICT (ts) DO NOTHING",
        *[sample[c] for c in SAMPLE_COLUMNS],
    )


async def prune(db: Any, retention_days: int = RETENTION_DAYS) -> int:
    """Delete samples older than the retention window. Returns the number of rows removed."""
    return await db.execute(
        "DELETE FROM cluster_overview_samples WHERE ts < now() - make_interval(days => %s)",
        retention_days,
    )


class ClusterOverviewService:
    """Registry service 'cluster_overview'."""

    def __init__(self, db: Any) -> None:
        self._db = db

    async def latest_sample(self) -> dict[str, Any] | None:
        row = await self._db.fetchrow(
            f"SELECT {', '.join(SAMPLE_COLUMNS)} FROM cluster_overview_samples ORDER BY ts DESC LIMIT 1"
        )
        return dict(row) if row else None


async def startup(ctx: Any) -> None:
    ctx.registry.register("service", FEATURE_ID, ClusterOverviewService(ctx.db))
