"""Drop the seeded schemas so the demo data can be rebuilt from scratch.

Only the schemas this seeder creates are touched: iceberg.kpi, iceberg.marts, iceberg.stg,
iceberg.tpcds_raw and iceberg.tpch_raw. Dependent objects go first: views before tables, and the
KPI/mart/staging layers before the raw schemas they read. Schemas are dropped per object (no CASCADE)
because the Iceberg connector does not support it.

Usage:
    python scripts/seed/reset.py --dry-run   # list what would be dropped
    python scripts/seed/reset.py             # drop everything, then re-run seed_warehouse and seed_graph
"""

from __future__ import annotations

import argparse
import sys

from common import Trino, list_schemas, list_tables

CATALOG = "iceberg"
# Dependents first: graph layers read the raw schemas, so they are dropped before them.
SEEDED_SCHEMAS = ("kpi", "marts", "stg", "tpcds_raw", "tpch_raw")


def plan_reset(
    existing_schemas: set[str], tables_by_schema: dict[str, dict[str, str]]
) -> list[str]:
    """Statements that drop every seeded object that exists, in dependency order."""
    statements: list[str] = []
    for schema in SEEDED_SCHEMAS:
        if schema not in existing_schemas:
            continue
        tables = tables_by_schema.get(schema, {})
        views = sorted(name for name, kind in tables.items() if kind == "VIEW")
        base = sorted(name for name, kind in tables.items() if kind != "VIEW")
        for name in views:
            statements.append(f"DROP VIEW IF EXISTS {CATALOG}.{schema}.{name}")
        for name in base:
            statements.append(f"DROP TABLE IF EXISTS {CATALOG}.{schema}.{name}")
        statements.append(f"DROP SCHEMA IF EXISTS {CATALOG}.{schema}")
    return statements


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the drop statements without running them",
    )
    parser.add_argument("--trino-url", default=None, help="override CONSOLE_TRINO_URL")
    args = parser.parse_args(argv)

    with Trino(args.trino_url) if args.trino_url else Trino() as trino:
        existing = list_schemas(trino, CATALOG)
        tables = {
            s: list_tables(trino, CATALOG, s) for s in SEEDED_SCHEMAS if s in existing
        }
        statements = plan_reset(existing, tables)
        if not statements:
            print("nothing to reset: no seeded schemas exist")
            return 0
        for sql in statements:
            if args.dry_run:
                print(f"[plan] {sql}")
                continue
            print(f"[run ] {sql}")
            trino.execute(sql)
    return 0


if __name__ == "__main__":
    sys.exit(main())
