"""SQL normalisation used to compare bundle DDL / comments with the live state (whitespace and case insensitive)."""

from __future__ import annotations

import re

from starkey_api.core.comments import strip_tail

_QUOTED = re.compile(r"('(?:[^']|'')*'|\"(?:[^\"]|\"\")*\")")
_LOC = re.compile(r"\s*,?\s*\b(?:location|external_location|metadata_location|s3_location)\s*=\s*'(?:[^']|'')*'", re.I)


def normalize_ddl(sql: str) -> str:
    """Lowercase everything outside quotes, collapse whitespace, drop storage locations and comment tails."""
    sql = _LOC.sub("", sql.replace("\r\n", "\n").strip().rstrip(";"))
    out: list[str] = []
    for i, part in enumerate(_QUOTED.split(sql)):
        if i % 2 == 0:
            out.append(re.sub(r"\s+", " ", part.lower()))
        elif part.startswith("'"):
            text = strip_tail(part[1:-1].replace("''", "'"))
            out.append("'" + text.replace("'", "''") + "'")
        else:
            out.append(part.lower())
    s = "".join(out)
    s = re.sub(r"\(\s*,", "(", s)
    s = re.sub(r"\s*with \(\s*\)", "", s)
    s = re.sub(r"\(\s+", "(", s)
    s = re.sub(r"\s+\)", ")", s)
    s = re.sub(r"\s*,\s*", ", ", s)
    return s.strip()


_COMMENT_STMT = re.compile(r"^\s*COMMENT\s+ON\s+(TABLE|VIEW|COLUMN)\s+(.+?)\s+IS\s+'((?:[^']|'')*)'\s*$", re.I | re.S)


def split_path(path: str) -> list[str]:
    parts: list[str] = []
    cur = ""
    q = False
    for ch in path:
        if ch == '"':
            q = not q
        elif ch == "." and not q:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return [p.lower() for p in parts]


def parse_comment(stmt: str) -> tuple[str, list[str], str] | None:
    """('table'|'view'|'column', [catalog, schema, object(, column)], text) or None when not a COMMENT ON."""
    m = _COMMENT_STMT.match(stmt)
    if not m:
        return None
    kind = m.group(1).lower()
    path = split_path(m.group(2).strip())
    if len(path) != (4 if kind == "column" else 3):
        return None
    return kind, path, m.group(3).replace("''", "'")
