"""Seed the shared fixture table iceberg.demo.t.

Many feature specs, the e2e smoke (iceberg.demo."t$snapshots") and live integration tests use
iceberg.demo.t as the canonical small Iceberg table. This creates it on a fresh stack with two
INSERT batches, so it has at least two snapshots.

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

BATCHES = (
    (
        "(1, 'alpha', 10.5, TIMESTAMP '2026-01-01 00:00:00'), "
        "(2, 'bravo', 20.0, TIMESTAMP '2026-01-01 00:05:00'), "
        "(3, 'charlie', 7.25, TIMESTAMP '2026-01-01 00:10:00')"
    ),
    (
        "(4, 'delta', 99.0, TIMESTAMP '2026-01-02 00:00:00'), "
        "(5, 'echo', 3.5, TIMESTAMP '2026-01-02 00:05:00')"
    ),
)


def plan_demo(schemas: set[str], tables: dict[str, str]) -> list[str]:
    """Pure planning: statements needed so that iceberg.demo.t exists with snapshots."""
    steps: list[str] = []
    if SCHEMA not in schemas:
        steps.append(f"CREATE SCHEMA {CATALOG}.{SCHEMA}")
    if TABLE in tables:
        return steps
    steps.append(
        f"CREATE TABLE {REF} (id bigint, name varchar, amount double, updated_at timestamp(6))"
    )
    steps.extend(f"INSERT INTO {REF} VALUES {rows}" for rows in BATCHES)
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
