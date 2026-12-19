# ruff: noqa: E501
"""Pure statement classification for release steps (no I/O).

`classify(sql, catalog)` returns a Parsed with the step kind, the canonical object fqn (lowercase, dot-joined),
column details for ALTER TABLE ... COLUMN statements and the body SELECT of views / CTAS / materialized views.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from console_api.core.sqlsafe import parse_fqn

_ID = r'(?:"(?:[^"]|"")+"|[A-Za-z_][\w$]*)'
NAME = rf"({_ID}(?:\s*\.\s*{_ID}){{0,3}})"
IDENT = rf"({_ID})"
_F = re.IGNORECASE | re.DOTALL

DATA_KINDS = frozenset({"insert", "delete", "update", "merge", "truncate"})
CREATE_KINDS = frozenset({"create_schema", "create_table", "create_view", "create_mv"})
REPLACE_KINDS = frozenset({"replace_view", "replace_mv"})
DROP_KINDS = frozenset({"drop_schema", "drop_table", "drop_view", "drop_mv"})
COLUMN_KINDS = frozenset({"add_column", "rename_column", "drop_column", "alter_column_type"})
KINDS = (
    CREATE_KINDS | REPLACE_KINDS | DROP_KINDS | COLUMN_KINDS | DATA_KINDS
    | {"rename_table", "alter_table", "comment", "other"}
)

# (kind, regex). First match wins, so the specific ALTER forms come before the generic one.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (k, re.compile(p, _F))
    for k, p in [
        ("create_schema", rf"^CREATE\s+SCHEMA\s+(?:IF\s+NOT\s+EXISTS\s+)?{NAME}"),
        ("drop_schema", rf"^DROP\s+SCHEMA\s+(?:IF\s+EXISTS\s+)?{NAME}"),
        ("create_mv", rf"^CREATE\s+(?:OR\s+REPLACE\s+)?MATERIALIZED\s+VIEW\s+(?:IF\s+NOT\s+EXISTS\s+)?{NAME}"),
        ("drop_mv", rf"^DROP\s+MATERIALIZED\s+VIEW\s+(?:IF\s+EXISTS\s+)?{NAME}"),
        ("create_view", rf"^CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(?:IF\s+NOT\s+EXISTS\s+)?{NAME}"),
        ("drop_view", rf"^DROP\s+VIEW\s+(?:IF\s+EXISTS\s+)?{NAME}"),
        ("create_table", rf"^CREATE\s+(?:OR\s+REPLACE\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?{NAME}"),
        ("drop_table", rf"^DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?{NAME}"),
        ("add_column", rf"^ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?{NAME}\s+ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?{IDENT}\s+(.+)$"),
        ("rename_column", rf"^ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?{NAME}\s+RENAME\s+COLUMN\s+(?:IF\s+EXISTS\s+)?{IDENT}\s+TO\s+{IDENT}\s*$"),
        ("drop_column", rf"^ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?{NAME}\s+DROP\s+COLUMN\s+(?:IF\s+EXISTS\s+)?{IDENT}\s*$"),
        ("alter_column_type", rf"^ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?{NAME}\s+ALTER\s+COLUMN\s+{IDENT}\s+SET\s+DATA\s+TYPE\s+(.+)$"),
        ("rename_table", rf"^ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?{NAME}\s+RENAME\s+TO\s+{NAME}\s*$"),
        ("alter_table", rf"^ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?{NAME}"),
        ("insert", rf"^INSERT\s+INTO\s+{NAME}"),
        ("delete", rf"^DELETE\s+FROM\s+{NAME}"),
        ("update", rf"^UPDATE\s+{NAME}"),
        ("merge", rf"^MERGE\s+INTO\s+{NAME}"),
        ("truncate", rf"^TRUNCATE\s+TABLE\s+{NAME}"),
        ("comment", rf"^COMMENT\s+ON\s+(?:TABLE|VIEW|COLUMN)\s+{NAME}"),
    ]
]


@dataclass
class Parsed:
    kind: str
    sql: str
    object: str | None = None  # canonical fqn of the object the statement changes (table for column ops)
    column: str | None = None
    new_column: str | None = None  # rename target / new column name
    column_type: str | None = None
    new_name: str | None = None  # rename_table target fqn
    or_replace: bool = False
    if_exists: bool = False  # IF EXISTS / IF NOT EXISTS present
    body: str | None = None  # SELECT body of a view / MV / CTAS
    errors: list[str] = field(default_factory=list)

    @property
    def level(self) -> str:
        """'schema' | 'table' | 'none'"""
        if self.kind in ("create_schema", "drop_schema"):
            return "schema"
        return "table" if self.object else "none"


def strip_comments(sql: str) -> str:
    """Leading -- and /* */ comments and trailing semicolons removed."""
    s = sql.strip()
    while True:
        if s.startswith("--"):
            nl = s.find("\n")
            s = s[nl + 1 :].lstrip() if nl >= 0 else ""
        elif s.startswith("/*"):
            end = s.find("*/")
            s = s[end + 2 :].lstrip() if end >= 0 else ""
        else:
            break
    return s.rstrip().rstrip(";").rstrip()


def split_statements(text: str) -> list[str]:
    """Split a script on top-level semicolons (quote-aware); blank statements dropped."""
    out: list[str] = []
    cur: list[str] = []
    q: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if q:
            cur.append(ch)
            if ch == q:
                if i + 1 < len(text) and text[i + 1] == q:
                    cur.append(text[i + 1])
                    i += 1
                else:
                    q = None
        elif ch in ("'", '"'):
            q = ch
            cur.append(ch)
        elif ch == "-" and text.startswith("--", i):
            nl = text.find("\n", i)
            nl = len(text) if nl < 0 else nl
            cur.append(text[i:nl])
            i = nl - 1
        elif ch == ";":
            s = "".join(cur).strip()
            if strip_comments(s):
                out.append(s)
            cur = []
        else:
            cur.append(ch)
        i += 1
    s = "".join(cur).strip()
    if strip_comments(s):
        out.append(s)
    return out


def canonical(name: str, catalog: str | None, parts_wanted: int = 3) -> str:
    """Lowercase dot-joined fqn; shorter names are prefixed with `catalog` up to `parts_wanted` parts."""
    parts = [p.lower() for p in parse_fqn(re.sub(r"\s*\.\s*", ".", name.strip()))]
    if len(parts) < parts_wanted and catalog:
        parts = [catalog.lower(), *parts] if len(parts) == parts_wanted - 1 else parts
    return ".".join(parts)


def _ident(s: str) -> str:
    return parse_fqn(s)[0].lower()


def body_after_as(sql: str, start: int = 0) -> str | None:
    """Text after the first top-level AS keyword at/after `start` (quote and paren aware)."""
    depth, i, n = 0, start, len(sql)
    q: str | None = None
    while i < n:
        ch = sql[i]
        if q:
            if ch == q:
                if i + 1 < n and sql[i + 1] == q:
                    i += 1
                else:
                    q = None
        elif ch in ("'", '"'):
            q = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and ch in "aA" and re.match(r"AS\b", sql[i : i + 3], re.I) and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] in "_$")):
            return sql[i + 2 :].strip() or None
        i += 1
    return None


def classify(sql: str, catalog: str | None = None) -> Parsed:
    text = strip_comments(sql)
    for kind, rx in _PATTERNS:
        m = rx.match(text)
        if not m:
            continue
        try:
            return _build(kind, text, m, catalog)
        except ValueError as e:
            return Parsed("other", text, errors=[f"cannot parse name: {e}"])
    return Parsed("other", text)


def _build(kind: str, text: str, m: re.Match[str], catalog: str | None) -> Parsed:
    head = text[: m.end()]
    or_replace = bool(re.match(r"^CREATE\s+OR\s+REPLACE\b", text, _F))
    if_exists = bool(re.search(r"\bIF\s+(?:NOT\s+)?EXISTS\b", head, _F))
    g = m.groups()
    if kind in ("create_schema", "drop_schema"):
        return Parsed(kind, text, canonical(g[0], catalog, 2), if_exists=if_exists)
    p = Parsed(kind, text, canonical(g[0], catalog, 3), or_replace=or_replace, if_exists=if_exists)
    if kind in ("create_view", "create_mv"):
        p.body = body_after_as(text, m.end())
        if or_replace:
            p.kind = "replace_view" if kind == "create_view" else "replace_mv"
    elif kind == "create_table":
        p.body = body_after_as(text, m.end())
    elif kind == "add_column":
        p.column, p.column_type = _ident(g[1]), g[2].strip()
        p.new_column = p.column
    elif kind == "rename_column":
        p.column, p.new_column = _ident(g[1]), _ident(g[2])
    elif kind == "drop_column":
        p.column = _ident(g[1])
    elif kind == "alter_column_type":
        p.column, p.column_type = _ident(g[1]), g[2].strip()
    elif kind == "rename_table":
        p.new_name = canonical(g[1], catalog, 3)
    return p


def inverse_rename(p: Parsed) -> str | None:
    if p.kind == "rename_column" and p.object and p.column and p.new_column:
        return f'ALTER TABLE {qname(p.object)} RENAME COLUMN "{p.new_column}" TO "{p.column}"'
    if p.kind == "rename_table" and p.object and p.new_name:
        return f"ALTER TABLE {qname(p.new_name)} RENAME TO {qname(p.object)}"
    return None


def qname(fqn: str) -> str:
    """Quote each part of a canonical fqn."""
    return ".".join('"' + p.replace('"', '""') + '"' for p in fqn.split("."))
