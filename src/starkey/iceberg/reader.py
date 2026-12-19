"""
Iceberg reader — scan tables with time-travel support via query hints.

Supports:
  SELECT * FROM mydb.events /*+ SNAPSHOT(12345678) */
  SELECT * FROM mydb.events /*+ AS_OF('2025-04-01 00:00:00') */
"""

from __future__ import annotations

import logging
from typing import Any

import pyarrow as pa

from starkey.config import TablePolicy, settings
from starkey.engine.arrow_compat import fetch_arrow

logger = logging.getLogger("starkey.iceberg.reader")


def _to_duckdb(node):
    """Trino -> DuckDB SQL, matching Trino results for to_hex(sha256(to_utf8(x))) (uppercase hex digest)."""
    from sqlglot import exp

    def fix(n):
        if isinstance(n, exp.Hex) and isinstance(n.this, exp.SHA2) and isinstance(n.this.this, exp.Encode):
            return exp.Upper(this=exp.func("sha256", n.this.this.this))
        return n

    return node.transform(fix).sql(dialect="duckdb")


def split_policy(policy: TablePolicy) -> tuple[list[str], str | None]:
    """Return (DuckDB select expressions, DuckDB WHERE predicate or None) for a table policy."""
    import sqlglot
    from sqlglot import exp

    projections: list[str] = []
    predicates: list[str] = []
    sel = (policy.select or "").strip()
    if sel:
        if not sel.lower().startswith("select"):
            sel = f"SELECT {sel}"
        tree = sqlglot.parse_one(sel, read="trino")
        if not isinstance(tree, exp.Select):
            raise ValueError(f"policy select for {policy.fqn} must be a SELECT")
        for e in tree.expressions:
            projections.append(_to_duckdb(e))
        where = tree.args.get("where")
        if where is not None:
            predicates.append(_to_duckdb(where.this))
    if policy.filter and policy.filter.strip():
        predicates.append(_to_duckdb(sqlglot.parse_one(policy.filter, read="trino")))
    where_sql = " AND ".join(f"({p})" for p in predicates) if predicates else None
    return projections, where_sql


def apply_policy(table: pa.Table, policy: TablePolicy) -> pa.Table:
    """Apply select/filter in a throwaway in-memory DuckDB so denied rows and clear text never reach the pod engine."""
    import duckdb

    projections, where_sql = split_policy(policy)
    if not projections and not where_sql:
        return table
    con = duckdb.connect(":memory:")
    try:
        con.register("_raw", table)
        sql = f"SELECT {', '.join(projections) if projections else '*'} FROM _raw"
        if where_sql:
            sql += f" WHERE {where_sql}"
        return fetch_arrow(con.execute(sql))
    finally:
        con.close()


class IcebergReader:
    """Reads Iceberg tables with time-travel support."""

    def __init__(self, catalog=None):
        self._catalog = catalog

    def set_catalog(self, catalog) -> None:
        self._catalog = catalog

    def _get_catalog(self):
        if self._catalog is not None:
            return self._catalog

        from pyiceberg.catalog import load_catalog

        config: dict[str, Any] = {"type": settings.iceberg_catalog_type}
        if settings.iceberg_catalog_type == "glue":
            config["warehouse"] = settings.iceberg_warehouse
            if settings.iceberg_glue_catalog_id:
                config["catalog-id"] = settings.iceberg_glue_catalog_id
        elif settings.iceberg_catalog_type == "rest":
            config["uri"] = settings.iceberg_catalog_uri
            config["warehouse"] = settings.iceberg_warehouse
            if settings.s3_endpoint_url:  # MinIO / on-prem S3 behind a REST catalog
                config["s3.endpoint"] = settings.s3_endpoint_url
                config["s3.region"] = settings.s3_region
                config["s3.force-virtual-addressing"] = str(not settings.s3_path_style).lower()
        elif settings.iceberg_catalog_type == "hive":
            config["uri"] = settings.hms_uri
            config["warehouse"] = settings.iceberg_warehouse

        self._catalog = load_catalog("default", **config)
        return self._catalog

    def scan(
        self,
        database: str,
        table_name: str,
        *,
        snapshot_id: int | None = None,
        as_of_timestamp: str | None = None,
        columns: list[str] | None = None,
        row_filter: str | None = None,
        limit: int | None = None,
    ) -> pa.Table:
        """Scan an Iceberg table, optionally at a specific snapshot or timestamp."""
        catalog = self._get_catalog()
        table = catalog.load_table(f"{database}.{table_name}")

        scan = table.scan()

        if snapshot_id is not None:
            scan = scan.use_ref(f"snapshot-{snapshot_id}")
            logger.info("Time-travel scan: snapshot_id=%d", snapshot_id)

        if columns:
            scan = scan.select(*columns)

        if row_filter:
            scan = scan.filter(row_filter)

        result = scan.to_arrow()

        if limit is not None:
            result = result.slice(0, limit)

        logger.info(
            "Scanned %s.%s: %d rows, snapshot=%s",
            database,
            table_name,
            len(result),
            snapshot_id or "latest",
        )
        return result

    def load_with_policy(self, policy: TablePolicy, *, snapshot_id: int | None = None) -> tuple[pa.Table, int | None]:
        """Scan a table and apply its select/filter policy. Returns (governed table, served snapshot id)."""
        catalog = self._get_catalog()
        table = catalog.load_table(f"{policy.schema_name}.{policy.table}")
        scan = table.scan()
        if snapshot_id is not None:
            scan = scan.use_ref(f"snapshot-{snapshot_id}")
        raw = scan.to_arrow()
        served = snapshot_id
        if served is None:
            snap = table.current_snapshot()
            served = snap.snapshot_id if snap is not None else None
        return apply_policy(raw, policy), served

    def scan_duckdb_sql(
        self,
        s3_path: str,
        *,
        snapshot_id: int | None = None,
        as_of_timestamp: str | None = None,
    ) -> str:
        """Generate DuckDB SQL for scanning an Iceberg table via iceberg_scan().

        This is used when routing to DuckDB directly for owned tables.
        """
        parts = [f"iceberg_scan('{s3_path}'"]
        if snapshot_id is not None:
            parts.append(f", snapshot_id={snapshot_id}")
        if as_of_timestamp is not None:
            parts.append(f", as_of_timestamp='{as_of_timestamp}'")
        parts.append(")")
        return "".join(parts)

    def list_snapshots(self, database: str, table_name: str) -> list[dict[str, Any]]:
        """List all snapshots for a table."""
        catalog = self._get_catalog()
        table = catalog.load_table(f"{database}.{table_name}")

        snapshots = []
        for snapshot in table.metadata.snapshots:
            snapshots.append({
                "snapshot_id": snapshot.snapshot_id,
                "timestamp_ms": snapshot.timestamp_ms,
                "summary": dict(snapshot.summary) if snapshot.summary else {},
                "parent_snapshot_id": snapshot.parent_snapshot_id,
            })
        return snapshots
