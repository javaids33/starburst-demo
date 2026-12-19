"""Pure template logic: definition validation, parameter coercion and ${name} rendering.

A template is `parameters` (list of {name, type, default?, required?}) plus `statements` (list of
{kind: 'sql', sql}) whose `${name}` references must all be declared. Types:

- identifier: 1-3 dotted plain identifiers, inlined unquoted
- table:      exactly catalog.schema.table (plain identifiers), inlined as canonical lowercase fqn and must exist
- string:     any text, rendered as a quoted SQL literal
- int:        integer, rendered as a number
- date:       YYYY-MM-DD, rendered as a quoted literal (templates CAST it as needed)
"""

from __future__ import annotations

import datetime as _dt
import re
from typing import Any

from ...core.sqlsafe import fqn, sql_literal

PARAM_TYPES = ("identifier", "table", "string", "int", "date")
IDENT_TYPES = ("identifier", "table")
MAX_PARAMS = 50
MAX_STATEMENTS = 100
TEMPLATE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
PART_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class TemplateError(ValueError):
    """Invalid template definition or parameter values (HTTP 422)."""


def referenced(sql: str) -> set[str]:
    return set(REF_RE.findall(sql or ""))


def _ident_parts(name: str, value: Any, *, parts: tuple[int, ...]) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TemplateError(f"parameter {name!r} must be a non-empty identifier")
    pieces = value.split(".")
    if len(pieces) not in parts or not all(PART_RE.match(p) for p in pieces):
        raise TemplateError(f"parameter {name!r}: invalid identifier {value!r}")
    return ".".join(pieces)


def coerce_value(name: str, ptype: str, value: Any) -> Any:
    """Validate one value for a declared type; returns the normalised value stored and rendered."""
    if ptype == "identifier":
        return _ident_parts(name, value, parts=(1, 2, 3))
    if ptype == "table":
        text = _ident_parts(name, value, parts=(3,))
        return fqn(*text.split("."))
    if ptype == "string":
        if not isinstance(value, str):
            raise TemplateError(f"parameter {name!r} must be a string")
        if len(value) > 1000:
            raise TemplateError(f"parameter {name!r} is longer than 1000 characters")
        return value
    if ptype == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise TemplateError(f"parameter {name!r} must be an integer")
        return value
    if ptype == "date":
        if not isinstance(value, str) or not DATE_RE.match(value):
            raise TemplateError(f"parameter {name!r} must be a date (YYYY-MM-DD)")
        try:
            _dt.date.fromisoformat(value)
        except ValueError as e:
            raise TemplateError(f"parameter {name!r} is not a valid date: {value!r}") from e
        return value
    raise TemplateError(f"parameter {name!r}: unknown type {ptype!r}")


def validate_definition(parameters: Any, statements: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Check a template's parameter declarations and statements; returns normalised copies."""
    if not isinstance(parameters, list):
        raise TemplateError("parameters must be a list")
    if len(parameters) > MAX_PARAMS:
        raise TemplateError(f"a template may declare at most {MAX_PARAMS} parameters")
    declared: dict[str, dict[str, Any]] = {}
    out_params: list[dict[str, Any]] = []
    for p in parameters:
        if not isinstance(p, dict):
            raise TemplateError("each parameter must be an object")
        name = p.get("name")
        if not isinstance(name, str) or not NAME_RE.match(name):
            raise TemplateError(f"invalid parameter name {name!r}")
        if name in declared:
            raise TemplateError(f"duplicate parameter {name!r}")
        ptype = p.get("type", "string")
        if ptype not in PARAM_TYPES:
            raise TemplateError(f"parameter {name!r}: type must be one of {', '.join(PARAM_TYPES)}")
        item: dict[str, Any] = {"name": name, "type": ptype}
        if "default" in p and p["default"] is not None:
            item["default"] = coerce_value(name, ptype, p["default"])
            item["required"] = bool(p.get("required", False))
        else:
            item["required"] = bool(p.get("required", True))
        declared[name] = item
        out_params.append(item)

    if not isinstance(statements, list) or not statements:
        raise TemplateError("a template needs at least one statement")
    if len(statements) > MAX_STATEMENTS:
        raise TemplateError(f"a template may have at most {MAX_STATEMENTS} statements")
    out_statements: list[dict[str, Any]] = []
    for i, st in enumerate(statements, 1):
        if not isinstance(st, dict) or st.get("kind", "sql") != "sql":
            raise TemplateError(f"statement {i}: only sql statements are allowed in a template")
        sql = st.get("sql")
        if not isinstance(sql, str) or not sql.strip():
            raise TemplateError(f"statement {i}: sql is empty")
        for ref in referenced(sql):
            if ref not in declared:
                raise TemplateError(f"statement {i} uses undeclared parameter ${{{ref}}}")
        out_statements.append({"kind": "sql", "sql": sql})
    return out_params, out_statements


def resolve_values(parameters: list[dict[str, Any]], supplied: Any) -> dict[str, Any]:
    """Merge supplied values over defaults. Rejects unknown names, missing required values and bad types."""
    if supplied is None:
        supplied = {}
    if not isinstance(supplied, dict):
        raise TemplateError("params must be an object")
    known = {p["name"]: p for p in parameters}
    unknown = sorted(set(supplied) - set(known))
    if unknown:
        raise TemplateError(f"unknown parameter(s): {', '.join(unknown)}")
    values: dict[str, Any] = {}
    for p in parameters:
        name = p["name"]
        if name in supplied and supplied[name] is not None:
            values[name] = coerce_value(name, p["type"], supplied[name])
        elif "default" in p:
            values[name] = p["default"]
        elif p.get("required", True):
            raise TemplateError(f"missing required parameter {name!r}")
    return values


def render(statements: list[dict[str, Any]], parameters: list[dict[str, Any]], values: dict[str, Any]) -> list[str]:
    """Substitute resolved values into each statement's sql."""
    types = {p["name"]: p["type"] for p in parameters}

    def rep(m: re.Match[str]) -> str:
        name = m.group(1)
        if name not in values:
            raise TemplateError(f"no value for parameter ${{{name}}}")
        value = values[name]
        if types.get(name) in IDENT_TYPES:
            return str(value)
        if types.get(name) == "int":
            return str(value)
        return sql_literal(value)

    return [REF_RE.sub(rep, st["sql"]) for st in statements]


def job_parameter_declarations(parameters: list[dict[str, Any]], values: dict[str, Any]) -> dict[str, Any]:
    """Job params (jobs_api contract) pinned to the resolved values, so a job rerun uses the same inputs."""
    out: dict[str, Any] = {}
    for p in parameters:
        name = p["name"]
        kind = "identifier" if p["type"] in IDENT_TYPES else "literal"
        out[name] = {"type": kind, "default": values[name], "required": True}
    return out
