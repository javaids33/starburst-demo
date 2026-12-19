"""Per-catalog federation health: connector_health probe/p95/error rate joined with source pull volume.

Read-only. connector_health is optional (its absence just leaves the probe fields null). The pushdown flag mirrors
tuning_advisor rule R6 (JDBC connector, >= 3 queries and >= 1 GB physical input) over the requested window.
"""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger("console.catalogs_admin")

GB = 1024**3
MIN_BYTES = 1 * GB
MIN_QUERIES = 3
JDBC_CONNECTORS = frozenset(
    {"postgresql", "mysql", "mariadb", "sqlserver", "oracle", "redshift", "singlestore", "clickhouse", "snowflake",
     "druid", "ignite", "phoenix5", "vertica"}
)

PULL_SQL = """
SELECT c AS catalog, count(*)::int AS n, coalesce(sum(physical_input_bytes), 0)::bigint AS bytes
  FROM query_events_completed, unnest(catalogs) AS c
 WHERE NOT internal AND end_time > now() - make_interval(mins => %s)
 GROUP BY c
"""


def pushdown_suspect(connector: str | None, queries: int, bytes_: int) -> bool:
    return str(connector or "").lower() in JDBC_CONNECTORS and queries >= MIN_QUERIES and bytes_ >= MIN_BYTES


async def catalog_health(ctx: Any, connectors: dict[str, str | None], minutes: int = 60) -> dict[str, dict[str, Any]]:
    """Per catalog: probe, latency, failure rate, p95, queries, bytes pulled and the pushdown flag."""
    out: dict[str, dict[str, Any]] = {}
    try:
        from console_api.features.connector_health import service as ch

        overview = await ch.catalog_overview(ctx.db, minutes)
        for it in overview.get("items", []):
            probe = it.get("probe") or {}
            win = it.get("window") or {}
            out[str(it["catalog"])] = {
                "probe_ok": probe.get("ok"),
                "probe_ts": probe.get("ts"),
                "latency_ms": probe.get("latency_ms"),
                "failure_rate": win.get("rate"),
                "p95_wall_s": win.get("p95_wall_s"),
            }
    except Exception:  # connector_health absent or failing: health columns stay empty
        log.debug("connector_health unavailable", exc_info=True)
    try:
        rows = await ctx.db.fetch(PULL_SQL, minutes)
    except Exception:
        log.debug("pull aggregate unavailable", exc_info=True)
        rows = []
    for r in rows:
        d = out.setdefault(str(r["catalog"]), {})
        d["queries"] = int(r["n"])
        d["bytes_pulled"] = int(r["bytes"] or 0)
    for name, d in out.items():
        d["pushdown_suspect"] = pushdown_suspect(connectors.get(name), int(d.get("queries") or 0),
                                                 int(d.get("bytes_pulled") or 0))
    return out
