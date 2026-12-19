"""Editor completion provider: join conditions after 'JOIN <t> ON' and common filters after WHERE.

Works on the (possibly unparseable) text before the cursor, so it uses light regexes, not sqlglot.
"""

from __future__ import annotations

import re
from typing import Any

from console_api.core.sqlsafe import fqn as make_fqn

from . import store

_TABLE = r'"?[\w$]+"?(?:\."?[\w$]+"?){0,2}'
_RESERVED = {
    "on", "where", "left", "right", "inner", "outer", "full", "cross", "join", "group", "order", "limit", "having",
    "union", "using", "natural", "select", "and", "or", "as", "with", "offset", "fetch", "window",
}
_NOT_ALIAS = "(?!(?:" + "|".join(sorted(_RESERVED)) + ")" + r"\b)"
_SRC = re.compile(
    rf"\b(from|join)\s+({_TABLE})(?:\s+(?:as\s+)?{_NOT_ALIAS}([A-Za-z_]\w*))?", re.I
)
_STOP = re.compile(r"\b(where|group\s+by|order\s+by|having|limit|union|join|select)\b", re.I)
SCORE_BASE = 1000


def _fq(raw: str, catalog: str | None, schema: str | None) -> str | None:
    parts = [p.strip('"') for p in raw.split(".")]
    if len(parts) == 3:
        return make_fqn(*parts)
    if len(parts) == 2 and catalog:
        return make_fqn(catalog, *parts)
    if len(parts) == 1 and catalog and schema:
        return make_fqn(catalog, schema, parts[0])
    return None


def sources(text: str, catalog: str | None, schema: str | None) -> list[dict[str, str]]:
    """Tables referenced after FROM/JOIN in the current statement: [{fqn, alias, ref}] in order."""
    stmt = text.rsplit(";", 1)[-1]
    out: list[dict[str, str]] = []
    for m in _SRC.finditer(stmt):
        f = _fq(m.group(2), catalog, schema)
        if not f:
            continue
        alias = m.group(3) or ""
        if alias.lower() in _RESERVED:
            alias = ""
        out.append({"fqn": f, "alias": alias, "ref": alias or m.group(2).split(".")[-1].strip('"')})
    return out


def context(text: str) -> str | None:
    """'join_on' right after JOIN <t> ON (or an AND in that condition), 'where' after WHERE/AND/OR, else None."""
    stmt = text.rsplit(";", 1)[-1]
    ons = list(re.finditer(rf"\bjoin\s+{_TABLE}(?:\s+(?:as\s+)?[A-Za-z_]\w*)?\s+on\b", stmt, re.I))
    on = ons[-1] if ons else None
    if on is not None:
        tail = stmt[on.end():]
        if not _STOP.search(tail) and re.search(r"(?:^|\band|\bor)\s+[\w.\"]*$", tail, re.I):
            return "join_on"
        if not _STOP.search(tail):
            return None
    whs = list(re.finditer(r"\bwhere\b", stmt, re.I))
    wh = whs[-1] if whs else None
    if wh is not None:
        tail = stmt[wh.end():]
        if not re.search(r"\b(group\s+by|order\s+by|having|limit|union|join)\b", tail, re.I) and (
            re.search(r"(?:^|\band|\bor|\()\s*[\w.\"]*$", tail, re.I) or not tail.strip()
        ):
            return "where"
    return None


def _label(count: int) -> str:
    return f"used by {count} {'person' if count == 1 else 'people'}"


def _qualify(pred: str, column: str, ref: str, multi: bool) -> str | None:
    if pred.lower().startswith(column.lower() + " ") or pred.lower().startswith(column.lower() + "("):
        return f"{ref}.{pred}" if multi else pred
    return None if multi else pred


async def suggest(
    ctx: Any, user: str, sql: str, cursor: int | None, catalog: str | None, schema: str | None, *, limit: int = 12
) -> list[dict[str, Any]]:
    text = sql if cursor is None else sql[:cursor]
    kind = context(text)
    if kind is None:
        return []
    v = await store.viewer_scope(ctx, user)
    src = sources(text, catalog, schema)
    out: list[dict[str, Any]] = []
    if kind == "join_on":
        if len(src) < 2:
            return []
        right, lefts = src[-1], src[:-1]
        for left in lefts:
            if left["fqn"] == right["fqn"]:
                continue
            for s in await store.join_suggestions(ctx, v, left["fqn"], right["fqn"], limit=5):
                cond = f"{left['ref']}.{s['left_column']} = {right['ref']}.{s['right_column']}"
                if cond.lower() in text.lower():
                    continue
                out.append({"label": cond, "insert_text": cond, "kind": "column",
                            "detail": f"{_label(s['users'])} - {s['queries']} queries",
                            "score": SCORE_BASE + s["users"]})
    else:
        multi = len({s["fqn"] for s in src}) > 1
        for s in src:
            for f in await store.filter_suggestions(ctx, v, s["fqn"], limit=4):
                q = _qualify(f["predicate"], f["column"], s["ref"], multi)
                if not q:
                    continue
                insert = q.split("?")[0].rstrip() + " "
                if not insert.strip() or insert.strip() == q:
                    insert = q
                out.append({"label": q, "insert_text": insert, "kind": "column",
                            "detail": f"filter {_label(f['users'])} - {f['queries']} queries",
                            "score": SCORE_BASE + f["users"]})
    out.sort(key=lambda i: -i["score"])
    return out[:limit]
