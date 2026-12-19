"""SQL-safety helpers and the canonical FQN helpers (FROZEN contract)."""

from __future__ import annotations

import re
from datetime import date, datetime, time
from decimal import Decimal

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")

META_KINDS = frozenset(
    {
        "snapshots",
        "history",
        "files",
        "partitions",
        "manifests",
        "all_manifests",
        "refs",
        "properties",
        "entries",
        "metadata_log_entries",
    }
)


def validate_ident(name: str) -> str:
    """Return name if it is a safe identifier, else raise ValueError."""
    if not isinstance(name, str) or not _IDENT_RE.match(name):
        raise ValueError(f"invalid identifier: {name!r}")
    return name


def quote_ident(name: str) -> str:
    """Validate and double-quote an identifier."""
    return '"' + validate_ident(name) + '"'


def qualified(catalog: str, schema: str, table: str) -> str:
    return ".".join(quote_ident(p) for p in (catalog, schema, table))


def meta_table(catalog: str, schema: str, table: str, kind: str) -> str:
    """Quoted reference to an Iceberg metadata table, e.g. "c"."s"."t$snapshots"."""
    if kind not in META_KINDS:
        raise ValueError(f"invalid metadata table kind: {kind!r}")
    validate_ident(catalog)
    validate_ident(schema)
    validate_ident(table)
    return f'"{catalog}"."{schema}"."{table}${kind}"'


def sql_literal(v: object) -> str:
    """Render a Python value as a Trino SQL literal."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, Decimal)):
        return str(v)
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            raise ValueError("non-finite float literal")
        return repr(v)
    if isinstance(v, datetime):
        return "TIMESTAMP '" + v.strftime("%Y-%m-%d %H:%M:%S.%f") + "'"
    if isinstance(v, date):
        return "DATE '" + v.isoformat() + "'"
    if isinstance(v, time):
        return "TIME '" + v.isoformat() + "'"
    return "'" + str(v).replace("'", "''") + "'"


def parse_fqn(s: str) -> list[str]:
    """Split a dotted name of 1-4 parts, honouring double quotes ("" escapes)."""
    parts: list[str] = []
    cur: list[str] = []
    in_q = False
    i = 0
    quoted_part = False
    while i < len(s):
        ch = s[i]
        if in_q:
            if ch == '"':
                if i + 1 < len(s) and s[i + 1] == '"':
                    cur.append('"')
                    i += 2
                    continue
                in_q = False
            else:
                cur.append(ch)
        elif ch == '"':
            if cur or quoted_part:
                raise ValueError(f"malformed name: {s!r}")
            in_q = True
            quoted_part = True
        elif ch == ".":
            if not cur and not quoted_part:
                raise ValueError(f"empty name part: {s!r}")
            parts.append("".join(cur))
            cur = []
            quoted_part = False
        else:
            if quoted_part:
                raise ValueError(f"malformed name: {s!r}")
            cur.append(ch)
        i += 1
    if in_q:
        raise ValueError(f"unterminated quote: {s!r}")
    if not cur and not quoted_part:
        raise ValueError(f"empty name part: {s!r}")
    parts.append("".join(cur))
    if not 1 <= len(parts) <= 4:
        raise ValueError(f"expected 1-4 name parts: {s!r}")
    return parts


def strip_meta_suffix(table: str) -> tuple[str, str | None]:
    """'t$snapshots' -> ('t', 'snapshots'); 't' -> ('t', None)."""
    base, sep, suffix = table.partition("$")
    return (base, suffix) if sep else (table, None)


def fqn(catalog: str, schema: str, table: str | None = None, column: str | None = None) -> str:
    """Canonical FQN: lowercase, unquoted, dot-joined. $suffix is stripped from table."""
    if table is None and column is not None:
        raise ValueError("column requires table")
    parts = [catalog, schema]
    if table is not None:
        parts.append(strip_meta_suffix(table)[0])
    if column is not None:
        parts.append(column)
    return ".".join(p.lower() for p in parts)


def split_fqn(s: str) -> tuple[str, ...]:
    """Split a canonical fqn into its parts (quote-aware, lowercased)."""
    return tuple(p.lower() for p in parse_fqn(s))
