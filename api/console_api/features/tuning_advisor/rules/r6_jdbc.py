"""R6 JDBC: JDBC catalogs reading large physical input -> predicate pushdown / system.query passthrough."""

from __future__ import annotations

from typing import Any

from . import Finding, Window, change

RULE_ID = "R6"
GB = 1024**3
MIN_BYTES = 1 * GB
MIN_QUERIES = 3
JDBC_CONNECTORS = frozenset(
    {"postgresql", "mysql", "mariadb", "sqlserver", "oracle", "redshift", "singlestore", "clickhouse", "snowflake",
     "druid", "ignite", "phoenix5", "vertica"}
)
POOL_KEYS = ("connection-pool.max-size", "connection-pool.min-size", "connection-pool.max-connection-lifetime")

AGG_SQL = """
SELECT c AS catalog, count(*)::int AS n, sum(physical_input_bytes)::bigint AS bytes
  FROM query_events_completed, unnest(catalogs) AS c
 WHERE NOT internal AND state = 'FINISHED' AND physical_input_bytes > 0
   AND end_time > now() - make_interval(secs => %s)
 GROUP BY c HAVING count(*) >= %s AND sum(physical_input_bytes) >= %s
 ORDER BY sum(physical_input_bytes) DESC
"""
SAMPLE_SQL = """
SELECT query_id, physical_input_bytes, wall_s FROM query_events_completed
 WHERE NOT internal AND state = 'FINISHED' AND %s = ANY(catalogs) AND physical_input_bytes > 0
   AND end_time > now() - make_interval(secs => %s)
 ORDER BY physical_input_bytes DESC LIMIT 5
"""


async def definition(ctx: Any, catalog: str) -> dict[str, Any] | None:
    """Managed catalog definition via catalogs_admin (None when unmanaged or the feature is absent)."""
    try:
        from console_api.features.catalogs_admin.service import CatalogsAdminService

        return await CatalogsAdminService(ctx).get_definition(catalog)
    except Exception:
        return None


async def live_connector(ctx: Any, catalog: str) -> str | None:
    try:
        res = await ctx.trino.execute(
            "SELECT connector_name FROM system.metadata.catalogs WHERE catalog_name = "
            f"'{catalog.replace(chr(39), chr(39) * 2)}'",
            source="console-tuning_advisor", timeout_s=15,
        )
    except Exception:
        return None
    return str(res.rows[0][0]) if not res.error and res.rows else None


async def evaluate(ctx: Any, window: Window) -> list[Finding]:
    out: list[Finding] = []
    for r in await ctx.db.fetch(AGG_SQL, window.seconds, MIN_QUERIES, MIN_BYTES):
        cat = r["catalog"]
        d = await definition(ctx, cat)
        connector = (d or {}).get("connector") or await live_connector(ctx, cat)
        if str(connector or "").lower() not in JDBC_CONNECTORS:
            continue
        props = (d or {}).get("properties") or {}
        pool = {k: props[k] for k in POOL_KEYS if k in props}
        pushdown = props.get("join-pushdown.enabled", "false")
        samples = await ctx.db.fetch(SAMPLE_SQL, cat, window.seconds)
        gb = r["bytes"] / GB
        max_size = pool.get("connection-pool.max-size", "10 (default)")
        out.append(
            Finding(
                rule_id=RULE_ID,
                severity="warning" if r["bytes"] >= 10 * GB else "info",
                scope_type="catalog", scope_name=cat,
                title=f"JDBC catalog {cat} read {gb:.1f}GB in {r['n']} queries",
                recommendation=(
                    f"Large scans of a {connector} source mean filters and aggregations are not pushed down. "
                    "Add selective predicates on indexed columns, enable join-pushdown.enabled, or run the heavy "
                    f"part inside the source with TABLE({cat}.system.query(query => '...')). Current pool "
                    f"max-size: {max_size}; keep it above the expected query concurrency but below the source's "
                    "max_connections (advice only: edit the catalog properties)."
                ),
                evidence=[
                    {"query_id": s["query_id"], "physical_input_bytes": s["physical_input_bytes"],
                     "wall_s": s["wall_s"], "pool": pool}
                    for s in samples
                ],
                suggested_change=change("catalog_property", "join-pushdown.enabled", pushdown, "true"),
            )
        )
    return out
