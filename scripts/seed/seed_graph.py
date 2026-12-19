"""Seed the demo dependency graph: iceberg.stg views, iceberg.marts (managed-MV layout), iceberg.kpi views.

The graph is defined by deploy/seed/graph/NN_*.sql, applied in filename order. Each object is one of:
  - a view:  CREATE OR REPLACE VIEW x AS ...
  - a managed-MV layout: CREATE TABLE x__v1 AS ... plus CREATE OR REPLACE VIEW x AS SELECT * FROM x__v1
    (the physical table is created only when missing, so reruns never rebuild data)
  - a comment: COMMENT ON VIEW x IS '...'
A `-- refresh: <cron>` comment above a statement sets refresh_cron for that object.

deploy/seed/graph/registry.json is generated from those files (--write-registry). A unit test keeps the
committed file in sync and checks that every depends_on entry is complete.

Usage:
    python scripts/seed/seed_graph.py                 # apply all graph SQL, then check every object is selectable
    python scripts/seed/seed_graph.py --break         # drop iceberg.stg.stg_orders (dependent KPIs now fail)
    python scripts/seed/seed_graph.py --fix           # recreate iceberg.stg.stg_orders
    python scripts/seed/seed_graph.py --check         # only check that every registered object is selectable
    python scripts/seed/seed_graph.py --write-registry
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from common import (
    GRAPH_DIR,
    Statement,
    Trino,
    TrinoError,
    list_schemas,
    list_tables,
    load_graph_statements,
    split_fqn,
)

CATALOG = "iceberg"
GRAPH_SCHEMAS = ("stg", "marts", "kpi")
RAW_SCHEMA = "tpch_raw"
BREAK_TARGET = "iceberg.stg.stg_orders"

_CREATE_TABLE = re.compile(
    r"^CREATE TABLE (?:IF NOT EXISTS )?(\S+) AS\s+(.*)$", re.DOTALL
)
_CREATE_VIEW = re.compile(r"^CREATE (?:OR REPLACE )?VIEW (\S+) AS\s+(.*)$", re.DOTALL)
_COMMENT_VIEW = re.compile(r"^COMMENT ON VIEW (\S+) IS '((?:[^']|'')*)'$", re.DOTALL)
_SELECT_FROM = re.compile(r"^SELECT \* FROM (\S+)$")
_REF = re.compile(r"\biceberg\.[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*\b")
_REFRESH = re.compile(r"^refresh:\s*(.+)$")
_PHYSICAL_SUFFIX = "__v1"


def classify(sql: str) -> tuple[str, str]:
    """Return (kind, fqn) for one statement: kind is 'table', 'view' or 'comment'."""
    if m := _CREATE_TABLE.match(sql):
        return "table", m.group(1)
    if m := _CREATE_VIEW.match(sql):
        return "view", m.group(1)
    if m := _COMMENT_VIEW.match(sql):
        return "comment", m.group(1)
    raise ValueError(f"unsupported graph statement: {sql[:80]!r}")


def _refs(body: str, exclude: set[str]) -> list[str]:
    out: list[str] = []
    for ref in _REF.findall(body):
        if ref not in exclude and ref not in out:
            out.append(ref)
    return out


def _refresh(st: Statement) -> str | None:
    for comment in st.comments:
        if m := _REFRESH.match(comment):
            return m.group(1).strip()
    return None


def build_registry(statements: list[Statement]) -> list[dict[str, Any]]:
    """Derive registry entries from the graph statements (the source of truth is the SQL)."""
    entries: dict[str, dict[str, Any]] = {}
    for st in statements:
        kind, name = classify(st.sql)
        if kind == "table":
            m = _CREATE_TABLE.match(st.sql)
            assert m is not None
            body = m.group(2).strip()
            if not name.endswith(_PHYSICAL_SUFFIX):
                raise ValueError(
                    f"physical table must end with {_PHYSICAL_SUFFIX}: {name}"
                )
            base = name[: -len(_PHYSICAL_SUFFIX)]
            if base in entries:
                raise ValueError(f"duplicate object: {base}")
            entries[base] = {
                "name": base.split(".")[-1],
                "kind": "mv",
                "fqn": base,
                "physical_fqn": name,
                "sql": body,
                "depends_on": _refs(body, {name, base}),
                "refresh_cron": _refresh(st),
                "description": None,
            }
        elif kind == "view":
            m = _CREATE_VIEW.match(st.sql)
            assert m is not None
            body = m.group(2).strip()
            sel = _SELECT_FROM.match(body)
            if name in entries and entries[name]["kind"] == "mv":
                if not sel or sel.group(1) != entries[name]["physical_fqn"]:
                    raise ValueError(f"view {name} must select from its physical table")
                continue
            if name in entries:
                raise ValueError(f"duplicate object: {name}")
            entries[name] = {
                "name": name.split(".")[-1],
                "kind": "view",
                "fqn": name,
                "sql": body,
                "depends_on": _refs(body, {name}),
                "refresh_cron": _refresh(st),
                "description": None,
            }
        else:
            m = _COMMENT_VIEW.match(st.sql)
            assert m is not None
            if name not in entries:
                raise ValueError(f"COMMENT ON VIEW for unknown object: {name}")
            entries[name]["description"] = m.group(2).replace("''", "'")
    return list(entries.values())


def write_registry(graph_dir: Path = GRAPH_DIR) -> Path:
    registry = build_registry(load_graph_statements(graph_dir))
    path = graph_dir / "registry.json"
    path.write_text(json.dumps(registry, indent=2) + "\n", encoding="utf-8")
    return path


def _ensure_schemas(trino: Trino, dry_run: bool) -> None:
    existing = list_schemas(trino, CATALOG)
    for schema in GRAPH_SCHEMAS:
        if schema not in existing:
            print(f"[run ] create schema {schema}")
            if not dry_run:
                trino.execute(f"CREATE SCHEMA {CATALOG}.{schema}")


def _check_upstream(trino: Trino, registry: list[dict[str, Any]]) -> None:
    """Fail early with a useful message if the raw warehouse has not been seeded."""
    graph = {e["fqn"] for e in registry} | {
        e["physical_fqn"] for e in registry if "physical_fqn" in e
    }
    upstream = {ref for e in registry for ref in e["depends_on"] if ref not in graph}
    missing = []
    for ref in sorted(upstream):
        _, schema, table = split_fqn(ref)
        if table not in list_tables(trino, CATALOG, schema):
            missing.append(ref)
    if missing:
        raise SystemExit(
            f"upstream tables missing: {', '.join(missing)}; run scripts/seed/seed_warehouse.py first"
        )


def apply(trino: Trino, statements: list[Statement], dry_run: bool = False) -> None:
    registry = build_registry(statements)
    if not dry_run:
        _check_upstream(trino, registry)
    _ensure_schemas(trino, dry_run)
    present: dict[str, set[str]] = {
        s: set(list_tables(trino, CATALOG, s)) for s in GRAPH_SCHEMAS
    }
    for st in statements:
        kind, name = classify(st.sql)
        _, schema, table = split_fqn(name)
        if kind == "table" and table in present.get(schema, set()):
            print(f"[skip] {name} exists (physical MV table is never rebuilt by seed)")
            continue
        print(f"[run ] {kind} {name}")
        if not dry_run:
            trino.execute(st.sql)
            present.setdefault(schema, set()).add(table)


def check(trino: Trino, registry: list[dict[str, Any]]) -> int:
    """Select from every registered object with LIMIT 0; return the number that fail."""
    failures = 0
    for entry in registry:
        try:
            trino.execute(f"SELECT * FROM {entry['fqn']} LIMIT 0")
            print(f"[ok  ] {entry['fqn']}")
        except TrinoError as exc:
            failures += 1
            print(f"[FAIL] {entry['fqn']}: {exc}", file=sys.stderr)
    return failures


def break_stg_orders(trino: Trino) -> None:
    print(f"[break] DROP VIEW IF EXISTS {BREAK_TARGET}")
    trino.execute(f"DROP VIEW IF EXISTS {BREAK_TARGET}")


def fix_stg_orders(trino: Trino, statements: list[Statement]) -> None:
    for st in statements:
        if classify(st.sql) == ("view", BREAK_TARGET):
            print(f"[fix ] recreate {BREAK_TARGET}")
            trino.execute(st.sql)
            return
    raise SystemExit(f"no CREATE VIEW for {BREAK_TARGET} in {GRAPH_DIR}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--break", dest="do_break", action="store_true", help=f"drop {BREAK_TARGET}"
    )
    group.add_argument("--fix", action="store_true", help=f"recreate {BREAK_TARGET}")
    group.add_argument(
        "--check", action="store_true", help="only select from every registered object"
    )
    group.add_argument(
        "--write-registry",
        action="store_true",
        help="regenerate deploy/seed/graph/registry.json",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the apply plan without executing it",
    )
    args = parser.parse_args(argv)

    if args.write_registry:
        print(f"wrote {write_registry()}")
        return 0

    statements = load_graph_statements()
    registry = build_registry(statements)
    with Trino() as trino:
        if args.do_break:
            break_stg_orders(trino)
            return 0
        if args.fix:
            fix_stg_orders(trino, statements)
            return 1 if check(trino, registry) else 0
        if args.check:
            return 1 if check(trino, registry) else 0
        apply(trino, statements, dry_run=args.dry_run)
        if args.dry_run:
            return 0
        failures = check(trino, registry)
        if failures:
            print(f"{failures} graph object(s) not selectable", file=sys.stderr)
            return 1
        print(f"graph seeded: {len(registry)} objects selectable")
        return 0


if __name__ == "__main__":
    sys.exit(main())
