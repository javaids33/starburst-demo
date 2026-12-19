"""Pure prompt-context building: rank tables, render compact DDL-like blocks within a token budget."""

from __future__ import annotations

import json
import math
import re
from typing import Any

CHARS_PER_TOKEN = 4
HEADER = "-- Trino schema context. Use fully qualified catalog.schema.table names.\n"
STOPWORDS = frozenset(
    "the a an of in on for to and or by with from at is are was were be me my show list give get what which who "
    "how many much all each per find top number count total please can you i we our their its this that these "
    "those do does did has have had than then them over under into out as it".split()
)
_WORD = re.compile(r"[a-z0-9]+")


def keywords(question: str) -> set[str]:
    out: set[str] = set()
    for w in _WORD.findall((question or "").lower()):
        if len(w) < 2 or w in STOPWORDS:
            continue
        out.add(w)
        if len(w) > 3 and w.endswith("s"):
            out.add(w[:-1])
    return out


def _tokens(text: str | None) -> set[str]:
    toks: set[str] = set()
    for w in _WORD.findall((text or "").lower().replace("_", " ")):
        toks.add(w)
        if len(w) > 3 and w.endswith("s"):
            toks.add(w[:-1])
    return toks


def score(row: dict[str, Any], kws: set[str]) -> float:
    """Keyword overlap (table name 3, column name 1, comments 0.5) + log popularity."""
    parts = str(row["fqn"]).split(".")
    s = 3.0 * len(kws & _tokens(parts[-1]))
    s += 1.0 * len(kws & _tokens(parts[1] if len(parts) > 1 else ""))
    cols = row.get("columns") or []
    col_tokens: set[str] = set()
    comment_tokens = _tokens(row.get("comment"))
    for c in cols:
        col_tokens |= _tokens(c.get("name"))
        comment_tokens |= _tokens(c.get("comment"))
    s += 1.0 * len(kws & col_tokens)
    s += 0.5 * len(kws & comment_tokens)
    return s + math.log1p(max(int(row.get("popularity") or 0), 0)) * 0.5


def rank(rows: list[dict[str, Any]], question: str) -> list[dict[str, Any]]:
    kws = keywords(question)
    return sorted(rows, key=lambda r: (-score(r, kws), str(r["fqn"])))


def _oneline(s: Any, limit: int = 120) -> str:
    t = " ".join(str(s).split())
    return t if len(t) <= limit else t[: limit - 3] + "..."


def render_block(row: dict[str, Any], *, comments: bool = True, sample: bool = True) -> str:
    lines: list[str] = []
    if comments and row.get("comment"):
        lines.append(f"-- {_oneline(row['comment'])}")
    cols = row.get("columns") or []
    body = []
    for i, c in enumerate(cols):
        sep = "," if i < len(cols) - 1 else ""
        cm = f" -- {_oneline(c['comment'], 80)}" if comments and c.get("comment") else ""
        body.append(f"  {c['name']} {c['type']}{sep}{cm}")
    lines.append(f"CREATE TABLE {row['fqn']} (")
    lines.extend(body)
    lines.append(");")
    rows = row.get("sample_rows") if sample else None
    if rows:
        lines.append("-- sample: " + _oneline(json.dumps(rows, default=str, separators=(",", ":")), 400))
    return "\n".join(lines) + "\n"


def join_hints(included: list[str], joins: list[dict[str, Any]]) -> list[str]:
    inc = set(included)
    pairs = [j for j in joins if j["a"] in inc and j["b"] in inc]
    pairs.sort(key=lambda j: (-int(j["count"]), j["a"], j["b"]))
    return [f"-- join hint: {j['a']} <-> {j['b']} ({j['count']} co-queries)" for j in pairs]


def build_context(
    rows: list[dict[str, Any]], joins: list[dict[str, Any]], question: str, budget_tokens: int
) -> tuple[str, list[str]]:
    """Return (context, [fqn included, most relevant first]); len(context) <= budget_tokens * 4 always."""
    limit = max(int(budget_tokens), 0) * CHARS_PER_TOKEN
    if not rows or limit <= 0:
        return "", []
    out = HEADER if len(HEADER) <= limit else ""
    used = len(out)
    included: list[str] = []
    for row in rank(rows, question):
        for kw in ({}, {"sample": False}, {"sample": False, "comments": False}):
            block = render_block(row, **kw)  # type: ignore[arg-type]
            if used + len(block) <= limit:
                out += block
                used += len(block)
                included.append(row["fqn"])
                break
    for hint in join_hints(included, joins):
        if used + len(hint) + 1 > limit:
            break
        out += hint + "\n"
        used += len(hint) + 1
    if not included:
        return "", []
    return out, included
