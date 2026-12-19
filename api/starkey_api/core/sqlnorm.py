"""SQL normalisation and fingerprints (pure, no dependencies)."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

_IDENT_CHAR = re.compile(r"[A-Za-z0-9_$]")
_IN_LIST = re.compile(r"\bin\s*\(\s*\?(?:\s*,\s*\?)*\s*\)")
_WS = re.compile(r"\s+")


def _sha1_16(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def normalize_sql(sql: str | None) -> str:
    """Strip comments, lowercase outside quoted identifiers, literals -> ?, IN lists -> IN (?),
    collapse whitespace, drop trailing semicolons."""
    if not sql:
        return ""
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if c == "-" and nxt == "-":  # line comment
            j = sql.find("\n", i)
            i = n if j < 0 else j
            out.append(" ")
        elif c == "/" and nxt == "*":  # block comment
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
        elif c == "'":  # string literal ('' escapes)
            i += 1
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            out.append("?")
        elif c == '"' or c == "`":  # quoted identifier: keep verbatim
            j = i + 1
            while j < n:
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            out.append(sql[i : j + 1])
            i = j + 1
        elif (c.isdigit() or (c == "." and nxt.isdigit())) and not (
            out and out[-1] and _IDENT_CHAR.match(out[-1][-1])
        ):
            m = re.compile(r"(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?").match(sql, i)
            assert m is not None
            i = m.end()
            out.append("?")
        else:
            out.append(c.lower())
            i += 1
    text = "".join(out)
    text = _WS.sub(" ", text).strip()
    text = _IN_LIST.sub("in (?)", text)
    while text.endswith(";"):
        text = text[:-1].rstrip()
    return text


def fingerprint(sql: str | None) -> str:
    return _sha1_16(normalize_sql(sql))


def _node_names(node: Any) -> list[Any]:
    if not isinstance(node, dict):
        return []
    kids = [_node_names(c) for c in node.get("children") or []]
    return [node.get("name", "?"), kids]


def plan_hash(json_plan: str | dict | None) -> str | None:
    """sha1 of the plan's node-name tree (ignores ids, estimates and stats)."""
    if not json_plan:
        return None
    plan = json_plan
    if isinstance(plan, str):
        try:
            plan = json.loads(plan)
        except ValueError:
            return None
    if not isinstance(plan, dict) or not plan:
        return None
    def key(k: str) -> tuple[int, str]:
        return (0, f"{int(k):08d}") if str(k).isdigit() else (1, str(k))
    tree = [_node_names(plan[k]) for k in sorted(plan, key=key)]
    return _sha1_16(json.dumps(tree, separators=(",", ":")))
