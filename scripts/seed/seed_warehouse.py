"""Seed the raw warehouse: iceberg.tpch_raw and iceberg.tpcds_raw.

Copies TPC-H and TPC-DS tables from Trino's built-in tpch/tpcds connectors into the Iceberg
catalog, adds an append-only events table built in three INSERT batches (so it has snapshots),
and applies table and column comments.

Idempotent: only missing schemas, tables and out-of-date comments produce statements, so a
rerun on a seeded stack issues no DDL and exits 0 after verifying the row counts.

Usage:
    python scripts/seed/seed_warehouse.py              # tiny scale (default)
    python scripts/seed/seed_warehouse.py --scale sf1  # copy sf1 (scale is fixed at first creation)
    python scripts/seed/seed_warehouse.py --dry-run    # print the plan, execute nothing
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field

from common import (
    Trino,
    column_comments,
    list_schemas,
    list_tables,
    quote_literal,
    table_comments,
)

CATALOG = "iceberg"
SCALES = ("tiny", "sf1")
TPCH_SCHEMA = "tpch_raw"
TPCDS_SCHEMA = "tpcds_raw"
EVENTS_TABLE = "orders_events"

TPCH_TABLES = (
    "customer",
    "lineitem",
    "nation",
    "orders",
    "part",
    "partsupp",
    "region",
    "supplier",
)
TPCDS_TABLES = ("store_sales", "customer", "item", "date_dim", "store")

# Partitioning for the tables that benefit from it (Iceberg transform syntax).
PARTITIONING: dict[tuple[str, str], str] = {
    (TPCH_SCHEMA, "orders"): "ARRAY['month(orderdate)']",
    (TPCH_SCHEMA, "lineitem"): "ARRAY['month(shipdate)']",
}

TABLE_COMMENTS: dict[tuple[str, str], str] = {
    (TPCH_SCHEMA, "customer"): "TPC-H customers. Demo copy of tpch.<scale>.customer.",
    (
        TPCH_SCHEMA,
        "lineitem",
    ): "TPC-H line items, partitioned by ship month. Demo copy of tpch.<scale>.lineitem.",
    (
        TPCH_SCHEMA,
        "nation",
    ): "TPC-H nations (25 rows). Demo copy of tpch.<scale>.nation.",
    (
        TPCH_SCHEMA,
        "orders",
    ): "TPC-H orders, partitioned by order month. Demo copy of tpch.<scale>.orders.",
    (TPCH_SCHEMA, "part"): "TPC-H parts. Demo copy of tpch.<scale>.part.",
    (
        TPCH_SCHEMA,
        "partsupp",
    ): "TPC-H part-supplier pairs. Demo copy of tpch.<scale>.partsupp.",
    (
        TPCH_SCHEMA,
        "region",
    ): "TPC-H regions (5 rows). Demo copy of tpch.<scale>.region.",
    (TPCH_SCHEMA, "supplier"): "TPC-H suppliers. Demo copy of tpch.<scale>.supplier.",
    (
        TPCDS_SCHEMA,
        "store_sales",
    ): "TPC-DS store sales fact table. Demo copy of tpcds.<scale>.store_sales.",
    (
        TPCDS_SCHEMA,
        "customer",
    ): "TPC-DS customer dimension. Demo copy of tpcds.<scale>.customer.",
    (TPCDS_SCHEMA, "item"): "TPC-DS item dimension. Demo copy of tpcds.<scale>.item.",
    (
        TPCDS_SCHEMA,
        "date_dim",
    ): "TPC-DS calendar dimension. Demo copy of tpcds.<scale>.date_dim.",
    (
        TPCDS_SCHEMA,
        "store",
    ): "TPC-DS store dimension. Demo copy of tpcds.<scale>.store.",
    (
        TPCH_SCHEMA,
        EVENTS_TABLE,
    ): "Order lifecycle events built from TPC-H orders in three insert batches.",
}

COLUMN_COMMENTS: dict[tuple[str, str], dict[str, str]] = {
    (TPCH_SCHEMA, "orders"): {
        "orderkey": "Primary key of the order",
        "custkey": "Foreign key to customer.custkey",
        "orderstatus": "F = fulfilled, O = open, P = partial",
        "totalprice": "Order total price in USD",
        "orderdate": "Date the order was placed (partition source)",
    },
    (TPCH_SCHEMA, "lineitem"): {
        "orderkey": "Foreign key to orders.orderkey",
        "linenumber": "Line number within the order",
        "extendedprice": "Line price before discount",
        "discount": "Fractional discount between 0 and 0.10",
        "shipdate": "Ship date (partition source)",
    },
    (TPCH_SCHEMA, "customer"): {
        "custkey": "Primary key of the customer",
        "nationkey": "Foreign key to nation.nationkey",
        "mktsegment": "Market segment",
    },
    (TPCDS_SCHEMA, "store_sales"): {
        "ss_item_sk": "Item surrogate key",
        "ss_sold_date_sk": "Sold date surrogate key",
        "ss_net_paid": "Net amount paid for the sale",
    },
    (TPCH_SCHEMA, EVENTS_TABLE): {
        "event_id": "Synthetic id: orderkey * 10 + batch number",
        "event_type": "created, paid or closed",
        "event_ts": "Event timestamp",
    },
}


@dataclass(frozen=True)
class Step:
    sql: str
    note: str


@dataclass
class State:
    """What already exists in the warehouse, read once before planning."""

    schemas: set[str] = field(default_factory=set)
    tables: dict[str, dict[str, str]] = field(
        default_factory=dict
    )  # schema -> {table: type}
    table_comments: dict[tuple[str, str], str] = field(default_factory=dict)
    column_comments: dict[tuple[str, str], dict[str, str]] = field(default_factory=dict)

    def has_table(self, schema: str, table: str) -> bool:
        return table in self.tables.get(schema, {})


def read_state(trino: Trino) -> State:
    state = State(schemas=list_schemas(trino, CATALOG))
    for schema in (TPCH_SCHEMA, TPCDS_SCHEMA):
        if schema not in state.schemas:
            continue
        state.tables[schema] = list_tables(trino, CATALOG, schema)
        for name, comment in table_comments(trino, CATALOG, schema).items():
            state.table_comments[(schema, name)] = comment
        for table in state.tables[schema]:
            if (schema, table) in COLUMN_COMMENTS:
                state.column_comments[(schema, table)] = column_comments(
                    trino, CATALOG, schema, table
                )
    return state


def _ref(schema: str, table: str) -> str:
    return f"{CATALOG}.{schema}.{table}"


def _comment_steps(
    state: State, scale: str, schema: str, table: str, created: bool
) -> list[Step]:
    """COMMENT statements for a table and its columns, only where the live comment differs."""
    steps: list[Step] = []
    want_table = TABLE_COMMENTS.get((schema, table))
    if want_table is not None:
        want_table = want_table.replace("<scale>", scale)
    if want_table is not None and (
        created or state.table_comments.get((schema, table)) != want_table
    ):
        steps.append(
            Step(
                f"COMMENT ON TABLE {_ref(schema, table)} IS {quote_literal(want_table)}",
                f"comment {schema}.{table}",
            )
        )
    live_cols = state.column_comments.get((schema, table), {})
    for col, want in COLUMN_COMMENTS.get((schema, table), {}).items():
        if created or live_cols.get(col) != want:
            steps.append(
                Step(
                    f"COMMENT ON COLUMN {_ref(schema, table)}.{col} IS {quote_literal(want)}",
                    f"comment {schema}.{table}.{col}",
                )
            )
    return steps


def _ctas(scale: str, schema: str, table: str) -> Step:
    source = "tpch" if schema == TPCH_SCHEMA else "tpcds"
    clause = ""
    if (schema, table) in PARTITIONING:
        clause = f" WITH (partitioning = {PARTITIONING[(schema, table)]})"
    return Step(
        f"CREATE TABLE {_ref(schema, table)}{clause} AS SELECT * FROM {source}.{scale}.{table}",
        f"copy {source}.{scale}.{table} -> {schema}.{table}",
    )


def _events_steps() -> list[Step]:
    src = _ref(TPCH_SCHEMA, "orders")
    create = Step(
        f"CREATE TABLE {_ref(TPCH_SCHEMA, EVENTS_TABLE)} ("
        "event_id bigint, order_key bigint, event_type varchar, event_ts timestamp(6), amount double)",
        "create orders_events",
    )
    batches = [
        (
            "created",
            "orderkey * 10 + 1",
            "CAST(orderdate AS timestamp(6))",
            "TRUE",
        ),
        (
            "paid",
            "orderkey * 10 + 2",
            "CAST(date_add('day', 1, orderdate) AS timestamp(6))",
            "orderstatus <> 'P'",
        ),
        (
            "closed",
            "orderkey * 10 + 3",
            "CAST(date_add('day', 7, orderdate) AS timestamp(6))",
            "orderstatus = 'F'",
        ),
    ]
    steps = [create]
    for event_type, event_id, event_ts, where in batches:
        steps.append(
            Step(
                f"INSERT INTO {_ref(TPCH_SCHEMA, EVENTS_TABLE)} "
                f"SELECT {event_id} AS event_id, orderkey AS order_key, '{event_type}' AS event_type, "
                f"{event_ts} AS event_ts, totalprice AS amount FROM {src} WHERE {where}",
                f"insert {event_type} batch into orders_events",
            )
        )
    return steps


def plan_warehouse(state: State, scale: str) -> list[Step]:
    """Pure planning: the statements needed to bring the warehouse to the desired state."""
    if scale not in SCALES:
        raise ValueError(f"scale must be one of {SCALES}, got {scale!r}")
    steps: list[Step] = []
    for schema in (TPCH_SCHEMA, TPCDS_SCHEMA):
        if schema not in state.schemas:
            steps.append(
                Step(f"CREATE SCHEMA {CATALOG}.{schema}", f"create schema {schema}")
            )

    created: set[tuple[str, str]] = set()
    for schema, names in ((TPCH_SCHEMA, TPCH_TABLES), (TPCDS_SCHEMA, TPCDS_TABLES)):
        for table in names:
            if not state.has_table(schema, table):
                steps.append(_ctas(scale, schema, table))
                created.add((schema, table))

    if not state.has_table(TPCH_SCHEMA, EVENTS_TABLE):
        steps.extend(_events_steps())
        created.add((TPCH_SCHEMA, EVENTS_TABLE))

    if (TPCH_SCHEMA, "lineitem") in created:
        steps.append(
            Step(
                f"ALTER TABLE {_ref(TPCH_SCHEMA, 'lineitem')} EXECUTE optimize",
                "compact lineitem after load",
            )
        )

    for schema, table in TABLE_COMMENTS:
        if (schema, table) in created or state.has_table(schema, table):
            steps.extend(
                _comment_steps(state, scale, schema, table, (schema, table) in created)
            )
    return steps


def verify(trino: Trino, scale: str) -> list[str]:
    """Compare copied row counts with the source connector; return a list of problems."""
    problems: list[str] = []
    for schema, names in ((TPCH_SCHEMA, TPCH_TABLES), (TPCDS_SCHEMA, TPCDS_TABLES)):
        source = "tpch" if schema == TPCH_SCHEMA else "tpcds"
        for table in names:
            want = trino.scalar(f"SELECT count(*) FROM {source}.{scale}.{table}")
            got = trino.scalar(f"SELECT count(*) FROM {_ref(schema, table)}")
            if want != got:
                problems.append(f"{schema}.{table}: expected {want} rows, found {got}")
    snapshots = trino.scalar(
        f'SELECT count(*) FROM {CATALOG}.{TPCH_SCHEMA}."{EVENTS_TABLE}$snapshots"'
    )
    if snapshots < 3:
        problems.append(
            f"{EVENTS_TABLE}: expected at least 3 snapshots, found {snapshots}"
        )
    return problems


def run(trino: Trino, scale: str, dry_run: bool = False) -> int:
    state = read_state(trino)
    steps = plan_warehouse(state, scale)
    if not steps:
        print("warehouse already seeded: no DDL or DML needed")
    for step in steps:
        if dry_run:
            print(f"[plan] {step.note}: {step.sql[:120]}")
            continue
        print(f"[run ] {step.note}")
        trino.execute(step.sql)
    if dry_run:
        return 0
    problems = verify(trino, scale)
    for problem in problems:
        print(f"[FAIL] {problem}", file=sys.stderr)
    if problems:
        return 1
    print(
        f"verified: {len(TPCH_TABLES) + len(TPCDS_TABLES)} copied tables match tpch/tpcds.{scale}"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--scale", choices=SCALES, default="tiny")
    parser.add_argument(
        "--dry-run", action="store_true", help="print the plan without executing it"
    )
    parser.add_argument("--trino-url", default=None, help="override STARKEY_TRINO_URL")
    args = parser.parse_args(argv)
    with Trino(args.trino_url) if args.trino_url else Trino() as trino:
        return run(trino, args.scale, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
