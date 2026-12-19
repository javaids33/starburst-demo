"""sqlglot safety guard: exactly one read-only statement (SELECT/WITH/SHOW/DESCRIBE/EXPLAIN), else rejected."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

logging.getLogger("sqlglot").setLevel(logging.ERROR)  # "falling back to Command" warnings are noise

_FENCE = re.compile(r"```[ \t]*(?:sql|trino|presto)?[ \t]*\r?\n(.*?)```", re.I | re.S)
_EXPLAIN = re.compile(
    r"^\s*explain\s*(\((?P<opts>[^)]*)\))?\s*(?P<analyze>analyze\s+(verbose\s+)?)?(?P<rest>.*)$", re.I | re.S
)

_QUERY_TYPES = (exp.Select, exp.SetOperation, exp.Subquery, exp.Values, exp.Show, exp.Describe)
_FORBIDDEN = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command,
    exp.Use, exp.TruncateTable, exp.Grant, exp.Set,
)


@dataclass
class GuardResult:
    ok: bool
    sql: str = ""
    reason: str = ""
    validate_sql: str = ""  # statement to feed EXPLAIN (TYPE VALIDATE) (an EXPLAIN is unwrapped)


def extract_sql(text: str) -> tuple[str, str]:
    """-> (sql, explanation). Uses the first fenced block; falls back to the whole text when it looks like SQL."""
    m = _FENCE.search(text or "")
    if m:
        sql = m.group(1).strip()
        expl = (text[: m.start()] + text[m.end():]).strip()
        return sql, expl
    t = (text or "").strip()
    if re.match(r"(?i)^(select|with|show|describe|explain|values)\b", t):
        return t, ""
    return "", t


def guard(sql: str) -> GuardResult:
    sql = (sql or "").strip().rstrip(";").strip() if sql else ""
    if not sql:
        return GuardResult(False, sql, "no SQL statement found in the model response")
    try:
        stmts = [s for s in sqlglot.parse(sql, dialect="trino") if s is not None]
    except SqlglotError as e:
        return GuardResult(False, sql, f"SQL could not be parsed: {str(e)[:200]}")
    if len(stmts) != 1:
        return GuardResult(False, sql, f"exactly one statement is allowed, found {len(stmts)}")
    stmt = stmts[0]
    if isinstance(stmt, exp.Command):
        if str(stmt.this).upper() != "EXPLAIN":
            return GuardResult(False, sql, f"{str(stmt.this).upper()} statements are not allowed")
        m = _EXPLAIN.match(sql)
        if m is None or m.group("analyze") or re.search(r"\banalyze\b", m.group("opts") or "", re.I):
            return GuardResult(False, sql, "EXPLAIN ANALYZE executes the query and is not allowed")
        inner = guard(m.group("rest"))
        if not inner.ok:
            return GuardResult(False, sql, f"EXPLAIN of a disallowed statement: {inner.reason}")
        return GuardResult(True, sql, validate_sql=inner.sql)
    if not isinstance(stmt, _QUERY_TYPES):
        return GuardResult(False, sql, f"{type(stmt).__name__.upper()} statements are not allowed")
    bad = next(stmt.find_all(*_FORBIDDEN), None)
    if bad is not None:
        return GuardResult(False, sql, f"{type(bad).__name__.upper()} is not allowed inside a query")
    return GuardResult(True, sql, validate_sql=sql)
