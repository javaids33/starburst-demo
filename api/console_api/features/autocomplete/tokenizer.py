"""Lightweight SQL cursor-context analysis (no full parse; tolerant of half-typed statements)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_STRING_RE = re.compile(r"'(?:[^']|'')*'?")
_LINE_COMMENT_RE = re.compile(r"--[^\n]*")
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?(?:\*/|$)", re.S)
_WORD_RE = re.compile(r'([A-Za-z_0-9$."]*)$')
_CLAUSE_RE = re.compile(
    r"\b(select|from|join|where|on|group\s+by|order\s+by|having|into|table|update|using|set|limit|"
    r"union|with|insert|create|drop|describe|values|and|or|qualify|window)\b",
    re.I,
)
_TABLE_CLAUSES = {"from", "join", "into", "table", "update", "describe", "drop"}
_REF = r'((?:"[^"]+"|[A-Za-z_][A-Za-z0-9_$]*)(?:\s*\.\s*(?:"[^"]+"|[A-Za-z_][A-Za-z0-9_$]*)){0,2})'
_FROM_RE = re.compile(r"\b(?:from|join)\s+" + _REF + r"(?:\s+(?:as\s+)?([A-Za-z_][A-Za-z0-9_]*))?", re.I)
_COMMA_RE = re.compile(r"\s*,\s*" + _REF + r"(?:\s+(?:as\s+)?([A-Za-z_][A-Za-z0-9_]*))?", re.I)

NOT_ALIAS = {
    "where", "on", "join", "left", "right", "inner", "outer", "full", "cross", "natural", "group", "order",
    "having", "limit", "union", "intersect", "except", "using", "offset", "fetch", "window", "qualify",
    "select", "from", "tablesample", "for", "with", "set", "when", "and", "or", "as",
}


def clean_sql(sql: str) -> str:
    """Blank out comments and string literals (keeps length-insensitive structure)."""
    sql = _BLOCK_COMMENT_RE.sub(" ", sql)
    sql = _LINE_COMMENT_RE.sub(" ", sql)
    return _STRING_RE.sub("''", sql)


def _unq(part: str) -> str:
    part = part.strip()
    return part[1:-1] if len(part) >= 2 and part[0] == part[-1] == '"' else part


def split_ref(ref: str) -> tuple[str, ...]:
    return tuple(_unq(p) for p in re.split(r"\s*\.\s*", ref.strip()) if p != "")


@dataclass
class TableRef:
    parts: tuple[str, ...]  # 1..3 parts as written (unquoted)
    alias: str | None = None


@dataclass
class Context:
    word: str  # the (possibly dotted) token being completed
    qualifier: tuple[str, ...]  # parts before the last dot
    last: str  # text of the last segment (the actual prefix)
    clause: str | None  # last clause keyword before the word, lowercase
    table_context: bool
    tables: list[TableRef] = field(default_factory=list)


def find_tables(sql: str) -> list[TableRef]:
    out: list[TableRef] = []
    for m in _FROM_RE.finditer(sql):
        pos = m.end()
        alias = m.group(2)
        out.append(TableRef(split_ref(m.group(1)), alias if alias and alias.lower() not in NOT_ALIAS else None))
        # FROM a x, b y, c ...
        while True:
            c = _COMMA_RE.match(sql, pos)
            if not c:
                break
            alias = c.group(2)
            out.append(TableRef(split_ref(c.group(1)), alias if alias and alias.lower() not in NOT_ALIAS else None))
            pos = c.end()
    return out


def analyze(context_sql: str, prefix: str | None, cursor: int | None) -> Context:
    text = context_sql or ""
    pos = len(text) if cursor is None else max(0, min(cursor, len(text)))
    before = text[:pos]
    prefix = prefix or ""
    if text:
        m = _WORD_RE.search(before)
        word = m.group(1) if m else ""
        if prefix and not word.lower().endswith(prefix.lower().strip('"')):
            word = prefix  # editor sent a prefix that does not match the text; trust it
        before = before[: len(before) - len(m.group(1))] if m else before
    else:
        word = prefix
        before = ""
    word = word.replace('"', "")
    parts = word.split(".")
    qualifier = tuple(p for p in parts[:-1])
    last = parts[-1]
    cleaned = clean_sql(before)
    clause = None
    for m in _CLAUSE_RE.finditer(cleaned):
        clause = re.sub(r"\s+", " ", m.group(1).lower())
    return Context(
        word=word,
        qualifier=qualifier,
        last=last,
        clause=clause,
        table_context=clause in _TABLE_CLAUSES,
        tables=find_tables(clean_sql(text)),
    )
