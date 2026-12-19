"""Rule framework: discovers rules/r*_*.py. Each exports RULE_ID and `async def evaluate(ctx, window)`.

`window` is a `Window` (lookback). Rules are pure over query_events aggregates; live Trino SQL is allowed.
Each Finding needs >= 3 sample query ids in `evidence` when that many exist.
"""

from __future__ import annotations

import importlib
import pkgutil
import re
from dataclasses import dataclass, field
from typing import Any

SEVERITIES = ("info", "warning", "critical")
SCOPE_TYPES = ("catalog", "session", "cluster", "table", "resource_group")
_RULE_MODULE_RE = re.compile(r"^r\d+_")


def severity_rank(s: str | None) -> int:
    return SEVERITIES.index(s) if s in SEVERITIES else -1


@dataclass(frozen=True)
class Window:
    hours: float = 24.0

    @property
    def seconds(self) -> float:
        return self.hours * 3600.0


@dataclass
class Finding:
    rule_id: str
    severity: str
    scope_type: str
    scope_name: str
    title: str
    recommendation: str
    evidence: list[dict[str, Any]] = field(default_factory=list)  # [{query_id, ...}], >= 3 sample ids
    suggested_change: dict[str, Any] = field(default_factory=dict)  # {kind, name, from, to, sql}

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            raise ValueError(f"invalid severity {self.severity!r}")
        if self.scope_type not in SCOPE_TYPES:
            raise ValueError(f"invalid scope_type {self.scope_type!r}")


def change(
    kind: str, name: str | None = None, frm: Any = None, to: Any = None, sql: str | None = None
) -> dict[str, Any]:
    """suggested_change: kind in session_property|catalog_property|table_property|resource_group|sql."""
    return {"kind": kind, "name": name, "from": frm, "to": to, "sql": sql}


def sample_evidence(rows: list[dict[str, Any]], limit: int = 5, **extra: Any) -> list[dict[str, Any]]:
    out = []
    for r in rows[:limit]:
        e = {"query_id": r["query_id"], **extra}
        out.append(e)
    return out


def discover() -> list[Any]:
    """Import every rules/r<N>_*.py module that exports RULE_ID and evaluate, sorted by RULE_ID."""
    mods = []
    for info in pkgutil.iter_modules(__path__):
        if not _RULE_MODULE_RE.match(info.name):
            continue
        mod = importlib.import_module(f"{__name__}.{info.name}")
        if isinstance(getattr(mod, "RULE_ID", None), str) and callable(getattr(mod, "evaluate", None)):
            mods.append(mod)
    return sorted(mods, key=lambda m: m.RULE_ID)
