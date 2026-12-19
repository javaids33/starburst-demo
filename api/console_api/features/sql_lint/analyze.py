"""Pure SQL analysis helpers (no I/O): sqlglot warnings and EXPLAIN IO parsing.

Positions are 1-based and relative to the statement text that was analysed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from sqlglot import exp, parse_one
from sqlglot.errors import SqlglotError

from console_api.core.sqlsafe import fqn

DIALECT = "trino"


@dataclass
class Finding:
    severity: str  # error | warning | info
    message: str
    line: int = 1
    col: int = 1


@dataclass
class Analysis:
    root: exp.Expression | None = None
    warnings: list[Finding] = field(default_factory=list)
    write_target: str | None = None  # fqn when resolvable from the statement text alone
    body_sql: str | None = None  # SQL whose reads EXPLAIN IO should inspect (CTAS: the SELECT only)


def strip_statement(sql: str) -> str:
    """Trailing whitespace and semicolons removed; leading text (and so positions) untouched."""
    return sql.rstrip().rstrip(";").rstrip()


def first_token_pos(sql: str) -> tuple[int, int]:
    """Line and column of the first non-blank character."""
    stripped = sql.lstrip()
    offset = len(sql) - len(stripped)
    before = sql[:offset]
    line = before.count("\n") + 1
    col = offset - (before.rfind("\n") + 1) + 1
    return line, col


def _target_table(root: exp.Expression) -> exp.Table | None:
    for node in [root.this, *(root.expressions or [])]:
        if isinstance(node, exp.Schema):
            node = node.this
        if isinstance(node, exp.Table):
            return node
    return None


WRITE_KINDS = (exp.Create, exp.Insert, exp.Delete, exp.Update, exp.Merge, exp.Drop, exp.TruncateTable)


def analyze(sql: str, catalog: str | None, schema: str | None) -> Analysis:
    """sqlglot pass: warnings, the write target, and the SELECT body of a CTAS. Parse failures yield no findings."""
    out = Analysis()
    text = strip_statement(sql)
    try:
        root = parse_one(text, read=DIALECT)
    except (SqlglotError, ValueError):
        return out
    out.root = root
    line, col = first_token_pos(sql)

    if isinstance(root, exp.Create) and isinstance(root.expression, exp.Query):
        out.body_sql = root.expression.sql(dialect=DIALECT)

    if isinstance(root, WRITE_KINDS):
        target = _target_table(root)
        if target is not None:
            tcat = target.catalog or catalog
            tsch = target.db or schema
            if tcat and tsch and target.name:
                out.write_target = fqn(tcat, tsch, target.name)
            if target.catalog and catalog and target.catalog.lower() != catalog.lower():
                out.warnings.append(
                    Finding(
                        "warning",
                        f"writes to catalog '{target.catalog}' but the session catalog is '{catalog}'",
                        line,
                        col,
                    )
                )

    if isinstance(root, exp.Drop):
        out.warnings.append(Finding("warning", "DROP removes the object and its data", line, col))
    elif isinstance(root, exp.TruncateTable):
        out.warnings.append(Finding("warning", "TRUNCATE deletes every row of the table", line, col))
    elif isinstance(root, exp.Delete) and root.args.get("where") is None:
        out.warnings.append(Finding("warning", "DELETE without WHERE deletes every row of the table", line, col))
    elif isinstance(root, exp.Update) and root.args.get("where") is None:
        out.warnings.append(Finding("warning", "UPDATE without WHERE changes every row of the table", line, col))
    return out


def _fqn_of(node: Any) -> str | None:
    """fqn of an EXPLAIN IO table entry: {catalog, schemaTable: {schema, table}}."""
    if not isinstance(node, dict):
        return None
    st = node.get("schemaTable") or {}
    cat, sch, tbl = node.get("catalog"), st.get("schema"), st.get("table")
    if not (cat and sch and tbl):
        return None
    return fqn(cat, sch, tbl)


def parse_explain_io(payload: str) -> tuple[list[str], str | None]:
    """Reads (sorted unique fqns) and write target (fqn or None) from an EXPLAIN (TYPE IO, FORMAT JSON) plan."""
    plan = json.loads(payload)
    reads = sorted({f for f in (_fqn_of(t.get("table")) for t in plan.get("inputTableColumnInfos") or []) if f})
    return reads, _fqn_of(plan.get("outputTable"))
