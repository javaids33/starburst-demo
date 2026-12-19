"""Seed the shared fixture table iceberg.demo.t.

Many feature specs, the e2e smoke (iceberg.demo."t$snapshots") and live integration tests use
iceberg.demo.t as the canonical small Iceberg table. This creates it on a fresh stack with two
INSERT batches copied from tpch.tiny.nation (25 rows), so it has at least two snapshots.

Idempotent: an existing table is left untouched (tests may have written to it), so a rerun on a
seeded stack issues no DDL or DML. reset.py does not drop the demo schema.

Usage:
    python scripts/seed/seed_demo.py            # create iceberg.demo.t if missing
    python scripts/seed/seed_demo.py --dry-run  # print the plan, execute nothing
"""

from __future__ import annotations

import argparse
import sys

from common import Trino, list_schemas, list_tables

CATALOG = "iceberg"
SCHEMA = "demo"
TABLE = "t"
REF = f"{CATALOG}.{SCHEMA}.{TABLE}"
MIN_SNAPSHOTS = 2

# The table is a copy of tpch.tiny.nation (25 rows), the shape the sidecar's live tests
# (sidecar/tests/test_trino_live.py: regionkey, 25 rows) and the old volumes had. Two batches,
# so it has at least two snapshots.
SOURCE = "tpch.tiny.nation"
BATCHES = ("regionkey < 3", "regionkey >= 3")


def plan_demo(schemas: set[str], tables: dict[str, str]) -> list[str]:
    """Pure planning: statements needed so that iceberg.demo.t exists with snapshots."""
    steps: list[str] = []
    if SCHEMA not in schemas:
        steps.append(f"CREATE SCHEMA {CATALOG}.{SCHEMA}")
    if TABLE in tables:
        return steps
    steps.append(
        f"CREATE TABLE {REF} (nationkey bigint, name varchar, regionkey bigint, comment varchar)"
    )
    steps.extend(f"INSERT INTO {REF} SELECT nationkey, name, regionkey, comment FROM {SOURCE} WHERE {w}" for w in BATCHES)
    steps.append(f"COMMENT ON TABLE {REF} IS 'Small demo fixture table used by smoke and integration tests.'")
    return steps


def run(trino: Trino, dry_run: bool = False) -> int:
    schemas = list_schemas(trino, CATALOG)
    tables = list_tables(trino, CATALOG, SCHEMA) if SCHEMA in schemas else {}
    steps = plan_demo(schemas, tables)
    if not steps:
        print(f"{REF} already seeded: no DDL or DML needed")
    for sql in steps:
        print(f"[{'plan' if dry_run else 'run '}] {sql[:120]}")
        if not dry_run:
            trino.execute(sql)
    if dry_run:
        return 0
    snapshots = trino.scalar(f'SELECT count(*) FROM {CATALOG}.{SCHEMA}."{TABLE}$snapshots"')
    if snapshots < MIN_SNAPSHOTS:
        print(f"[FAIL] {REF}: expected at least {MIN_SNAPSHOTS} snapshots, found {snapshots}", file=sys.stderr)
        return 1
    print(f"verified: {REF} has {snapshots} snapshot(s)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="print the plan without executing it")
    parser.add_argument("--trino-url", default=None, help="override CONSOLE_TRINO_URL")
    args = parser.parse_args(argv)
    with Trino(args.trino_url) if args.trino_url else Trino() as trino:
        return run(trino, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
