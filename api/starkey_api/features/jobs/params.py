"""${name} parameter substitution for job statements.

A version's `params` maps name -> declaration. A declaration is either a dict
`{"type": "literal"|"identifier", "default": ..., "required": bool}` or a bare value (a literal default).
`identifier` values are validated (dotted names allowed, each part must be a plain identifier) and inlined;
everything else goes through `sql_literal`.
"""

from __future__ import annotations

import re
from typing import Any

from ...core.sqlsafe import sql_literal, validate_ident

PARAM_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class ParamError(ValueError):
    """Bad or missing parameter (maps to HTTP 422)."""


def _decl(d: Any) -> dict[str, Any]:
    if isinstance(d, dict) and ("type" in d or "default" in d or "required" in d):
        return d
    return {"type": "literal", "default": d}


def referenced(sql: str) -> set[str]:
    return set(PARAM_RE.findall(sql or ""))


def validate_declarations(statements: list[dict[str, Any]], params: dict[str, Any]) -> None:
    """Every ${name} used by a sql statement must be declared; types must be known."""
    for name, d in (params or {}).items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(name)):
            raise ParamError(f"invalid parameter name {name!r}")
        t = _decl(d).get("type", "literal")
        if t not in ("literal", "identifier"):
            raise ParamError(f"parameter {name!r}: unknown type {t!r}")
    for i, st in enumerate(statements):
        if st.get("kind") == "sql":
            for n in referenced(st.get("sql", "")):
                if n not in (params or {}):
                    raise ParamError(f"statement {i + 1} uses undeclared parameter ${{{n}}}")


def resolve(declared: dict[str, Any], supplied: dict[str, Any] | None) -> dict[str, Any]:
    """Merge supplied values over defaults; reject unknown names and missing required values."""
    supplied = supplied or {}
    unknown = sorted(set(supplied) - set(declared or {}))
    if unknown:
        raise ParamError(f"unknown parameter(s): {', '.join(unknown)}")
    out: dict[str, Any] = {}
    for name, d in (declared or {}).items():
        dd = _decl(d)
        if name in supplied:
            out[name] = supplied[name]
            continue
        if "default" in dd:
            out[name] = dd["default"]
        elif dd.get("required", True):
            raise ParamError(f"missing required parameter {name!r}")
    # type check identifiers eagerly
    for name, v in out.items():
        if _decl(declared[name]).get("type") == "identifier":
            _ident(name, v)
    return out


def _ident(name: str, v: Any) -> str:
    parts = str(v).split(".")
    try:
        for p in parts:
            validate_ident(p)
    except ValueError as e:
        raise ParamError(f"parameter {name!r}: invalid identifier {v!r}") from e
    return ".".join(parts)


def substitute(sql: str, declared: dict[str, Any], values: dict[str, Any]) -> str:
    def rep(m: re.Match[str]) -> str:
        n = m.group(1)
        if n not in values:
            raise ParamError(f"no value for parameter ${{{n}}}")
        if _decl(declared.get(n)).get("type") == "identifier":
            return _ident(n, values[n])
        return sql_literal(values[n])

    return PARAM_RE.sub(rep, sql)
