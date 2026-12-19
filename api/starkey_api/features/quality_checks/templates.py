"""Check templates: compile (kind, params) to one SQL statement returning one number, and judge the result."""

from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from ...core.sqlsafe import parse_fqn, quote_ident, sql_literal, validate_ident

KINDS = (
    "row_count_min", "null_pct_max", "unique", "range", "custom_sql", "non_empty", "row_count_between",
    "scalar_threshold",
)
RAW_SQL_KINDS = ("custom_sql", "scalar_threshold")
SEVERITIES = ("info", "warning", "critical")
OPS = {"lt": "<", "lte": "<=", "gt": ">", "gte": ">=", "eq": "=", "ne": "<>"}

_START_RE = re.compile(r"^\s*(select|with|values|table)\b", re.I)


class CheckSpecError(ValueError):
    """Invalid check definition (HTTP 422)."""


def canonical_fqn(fqn: str) -> str:
    try:
        parts = parse_fqn(str(fqn))
    except ValueError as e:
        raise CheckSpecError(str(e)) from e
    if len(parts) != 3:
        raise CheckSpecError(f"fqn must be catalog.schema.table, got {fqn!r}")
    try:
        return ".".join(validate_ident(p).lower() for p in parts)
    except ValueError as e:
        raise CheckSpecError(str(e)) from e


def _table(fqn: str) -> str:
    return ".".join(quote_ident(p) for p in fqn.split("."))


def _num(params: dict[str, Any], key: str, required: bool = True) -> Decimal | None:
    v = params.get(key)
    if v is None:
        if required:
            raise CheckSpecError(f"param {key!r} is required")
        return None
    if isinstance(v, bool):
        raise CheckSpecError(f"param {key!r} must be a number")
    try:
        d = Decimal(str(v))
    except InvalidOperation as e:
        raise CheckSpecError(f"param {key!r} must be a number") from e
    if not d.is_finite():
        raise CheckSpecError(f"param {key!r} must be finite")
    return d


def _column(params: dict[str, Any]) -> str:
    col = params.get("column")
    if not col:
        raise CheckSpecError("param 'column' is required")
    try:
        return quote_ident(str(col))
    except ValueError as e:
        raise CheckSpecError(str(e)) from e


def _from(fqn: str, params: dict[str, Any]) -> str:
    base = f"FROM {_table(fqn)}"
    p = _num(params, "sample_pct", required=False)
    if p is not None:
        if not 0 < p <= 100:
            raise CheckSpecError("sample_pct must be in (0, 100]")
        base += f" TABLESAMPLE BERNOULLI({p})"
    return base


def validate_select(sql: str | None) -> str:
    if not sql or not sql.strip():
        raise CheckSpecError("sql is required for this check kind")
    s = sql.strip().rstrip(";").strip()
    if ";" in s:
        raise CheckSpecError("only a single statement is allowed")
    if not _START_RE.match(s):
        raise CheckSpecError("sql must be a read-only SELECT / WITH / VALUES query")
    return s


def compile_check(kind: str, fqn: str, params: dict[str, Any], sql: str | None = None) -> str:
    """Return the SQL to execute. Raises CheckSpecError for bad params."""
    if kind not in KINDS:
        raise CheckSpecError(f"unknown check kind {kind!r}; expected one of {list(KINDS)}")
    if kind == "custom_sql":
        return validate_select(sql)
    if kind == "scalar_threshold":
        if params.get("op") not in OPS:
            raise CheckSpecError(f"param 'op' must be one of {list(OPS)}")
        _num(params, "value")
        return validate_select(sql)
    if kind == "row_count_min":
        _num(params, "min")
        return f"SELECT count(*) FROM {_table(fqn)}"
    if kind == "row_count_between":
        lo, hi = _num(params, "min"), _num(params, "max")
        if lo is not None and hi is not None and lo > hi:
            raise CheckSpecError("min must be <= max")
        return f"SELECT count(*) FROM {_table(fqn)}"
    if kind == "non_empty":
        return f"SELECT count(*) FROM {_table(fqn)}"
    col = _column(params)
    src = _from(fqn, params)
    if kind == "null_pct_max":
        _num(params, "max_pct")
        return f"SELECT coalesce(100.0 * count_if({col} IS NULL) / nullif(count(*), 0), 0) {src}"
    if kind == "unique":
        return f"SELECT count(*) - count(DISTINCT {col}) {src}"
    # range
    lo, hi = _num(params, "min", required=False), _num(params, "max", required=False)
    if lo is None and hi is None:
        raise CheckSpecError("range needs 'min' and/or 'max'")
    conds = []
    if lo is not None:
        conds.append(f"{col} < {sql_literal(lo)}")
    if hi is not None:
        conds.append(f"{col} > {sql_literal(hi)}")
    return f"SELECT count_if({' OR '.join(conds)}) {src}"


def fingerprint(fqn: str, kind: str, params: dict[str, Any], sql: str) -> str:
    blob = json.dumps({"fqn": fqn, "kind": kind, "params": params, "sql": sql}, sort_keys=True, default=str)
    return hashlib.sha1(blob.encode()).hexdigest()[:16]


def to_decimal(v: Any) -> Decimal | None:
    if isinstance(v, bool):
        return Decimal(1 if v else 0)
    if v is None:
        return None
    try:
        d = Decimal(str(v))
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def _fmt(d: Decimal) -> str:
    return format(d.normalize(), "f") if d == d.to_integral() or abs(d) < Decimal("1e15") else str(d)


def evaluate(kind: str, params: dict[str, Any], rows: list[list[Any]]) -> tuple[str, Decimal | None, str]:
    """Judge the query result. Returns (status 'pass'|'fail'|'error', observed value, message)."""
    if kind == "custom_sql":
        if not rows:
            return "pass", None, "no rows returned"
        cell = rows[0][0] if rows[0] else None
        if cell is True:
            return "pass", Decimal(1), "first cell is true"
        if cell is False:
            return "fail", Decimal(0), "first cell is false"
        obs = to_decimal(cell)
        if obs is not None and obs == 0:
            return "pass", obs, "first cell is 0"
        return "fail", obs, f"first cell is {cell!r}"
    if not rows or not rows[0] or rows[0][0] is None:
        return "error", None, "query returned no value"
    obs = to_decimal(rows[0][0])
    if obs is None:
        return "error", None, f"query returned a non-numeric value {rows[0][0]!r}"
    o = _fmt(obs)
    try:
        if kind == "row_count_min":
            lo = _num(params, "min")
            assert lo is not None
            ok = obs >= lo
            return ("pass" if ok else "fail"), obs, f"row count {o} {'>=' if ok else '<'} min {_fmt(lo)}"
        if kind == "row_count_between":
            lo, hi = _num(params, "min"), _num(params, "max")
            ok = (lo is None or obs >= lo) and (hi is None or obs <= hi)
            rng = f"[{_fmt(lo) if lo is not None else '-inf'}, {_fmt(hi) if hi is not None else 'inf'}]"
            return ("pass" if ok else "fail"), obs, f"row count {o} {'within' if ok else 'outside'} {rng}"
        if kind == "non_empty":
            ok = obs > 0
            return ("pass" if ok else "fail"), obs, f"row count {o}" + ("" if ok else " (table is empty)")
        if kind == "null_pct_max":
            mx = _num(params, "max_pct")
            assert mx is not None
            ok = obs <= mx
            return ("pass" if ok else "fail"), obs, f"null pct {o} {'<=' if ok else '>'} max {_fmt(mx)}"
        if kind == "unique":
            ok = obs == 0
            return ("pass" if ok else "fail"), obs, "no duplicates" if ok else f"{o} duplicate values"
        if kind == "range":
            ok = obs == 0
            return ("pass" if ok else "fail"), obs, "all values in range" if ok else f"{o} values out of range"
        if kind == "scalar_threshold":
            thr = _num(params, "value")
            assert thr is not None
            op = params["op"]
            ok = {"lt": obs < thr, "lte": obs <= thr, "gt": obs > thr, "gte": obs >= thr,
                  "eq": obs == thr, "ne": obs != thr}[op]
            return ("pass" if ok else "fail"), obs, f"value {o} {OPS[op]} {_fmt(thr)} is {str(ok).lower()}"
    except CheckSpecError as e:
        return "error", obs, str(e)
    return "error", obs, f"unknown check kind {kind!r}"
