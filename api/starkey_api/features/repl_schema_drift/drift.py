"""Pure schema comparison: normalise Trino types, diff column lists, decide widening."""

from __future__ import annotations

import re
from typing import Any

_VARCHAR = re.compile(r"^(?:varchar|char)(?:\((\d+)\))?$")
_DECIMAL = re.compile(r"^decimal\((\d+),\s*(\d+)\)$")
_TS = re.compile(r"^(timestamp|time)(?:\(\d+\))?( with time zone)?$")


def norm(t: str) -> str:
    """Canonical type text; precision of timestamp/time and char/varchar family differences are ignored."""
    t = " ".join(str(t).lower().split())
    m = _TS.match(t)
    if m:
        return m.group(1) + (m.group(2) or "")
    m = _VARCHAR.match(t)
    if m:
        return f"varchar({m.group(1)})" if m.group(1) else "varchar"
    return t


def _varchar_len(t: str) -> int | None:
    """None = unbounded; -1 = not a varchar."""
    m = _VARCHAR.match(t)
    if not m:
        return -1
    return int(m.group(1)) if m.group(1) else None


def is_same(src: str, tgt: str) -> bool:
    s, t = norm(src), norm(tgt)
    if s == t:
        return True
    # Iceberg stores every varchar/char as unbounded string.
    return _varchar_len(s) != -1 and _varchar_len(t) is None


def can_widen(tgt: str, src: str) -> bool:
    """True when target type `tgt` can become `src` via ALTER COLUMN SET DATA TYPE (Iceberg promotion rules)."""
    t, s = norm(tgt), norm(src)
    if t == "integer" and s == "bigint":  # Iceberg only promotes int -> long
        return True
    if t == "real" and s == "double":
        return True
    mt, ms = _DECIMAL.match(t), _DECIMAL.match(s)
    if mt and ms:
        return mt.group(2) == ms.group(2) and int(ms.group(1)) > int(mt.group(1))
    lt, ls = _varchar_len(t), _varchar_len(s)
    if lt != -1 and ls != -1:
        return lt is not None and (ls is None or ls > lt)
    return False


def diff(source: list[tuple[str, str]], target: list[tuple[str, str]]) -> dict[str, list[dict[str, Any]]]:
    sm = {n.lower(): (n, t) for n, t in source}
    tm = {n.lower(): (n, t) for n, t in target}
    added = [{"column": sm[k][0], "type": sm[k][1]} for k in sm if k not in tm]
    dropped = [{"column": tm[k][0], "type": tm[k][1]} for k in tm if k not in sm]
    changed = [{"column": sm[k][0], "from": tm[k][1], "to": sm[k][1], "widenable": can_widen(tm[k][1], sm[k][1])}
               for k in sm if k in tm and not is_same(sm[k][1], tm[k][1])]
    return {"added": added, "dropped": dropped, "type_changed": changed}
