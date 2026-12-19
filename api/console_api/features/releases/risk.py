"""Risk scoring for release steps (pure)."""

from __future__ import annotations

from .ddl import COLUMN_KINDS, DATA_KINDS, DROP_KINDS

LEVELS = ("low", "medium", "high", "critical")

BASE: dict[str, str] = {
    "create_schema": "low", "create_table": "low", "create_view": "low", "create_mv": "low",
    "add_column": "low", "comment": "low",
    "replace_view": "medium", "replace_mv": "medium", "alter_column_type": "medium", "alter_table": "medium",
    "insert": "medium", "update": "medium", "merge": "medium", "other": "medium",
    "delete": "high", "truncate": "high", "rename_column": "high", "drop_column": "high", "rename_table": "high",
    "drop_table": "high", "drop_view": "high", "drop_mv": "high", "drop_schema": "high",
}
# kinds that can break something reading the object
BREAKING = (
    DROP_KINDS | {"rename_column", "drop_column", "rename_table", "alter_column_type", "replace_view", "replace_mv"}
)
HEAT_QUERIES_7D = 100  # reads in 7 days that make a breaking change riskier


def bump(level: str, n: int = 1) -> str:
    return LEVELS[min(len(LEVELS) - 1, LEVELS.index(level) + n)]


def worst(levels: list[str]) -> str:
    return max(levels, key=LEVELS.index) if levels else "low"


def step_risk(
    kind: str, exists: bool, downstream: int, queries_7d: int, irreversible: bool = False
) -> tuple[str, list[str]]:
    """(level, reasons). Breaking changes on objects that others read are escalated."""
    level = BASE.get(kind, "medium")
    reasons: list[str] = []
    if kind in BREAKING and exists:
        if downstream > 0:
            level = bump(level)
            reasons.append(f"{downstream} downstream object(s) depend on it")
        if queries_7d >= HEAT_QUERIES_7D:
            level = bump(level)
            reasons.append(f"hot: {queries_7d} reads in the last 7 days")
        elif queries_7d > 0:
            reasons.append(f"{queries_7d} reads in the last 7 days")
    if kind in DATA_KINDS and queries_7d >= HEAT_QUERIES_7D:
        level = bump(level)
        reasons.append(f"hot: {queries_7d} reads in the last 7 days")
    if irreversible:
        level = bump(level) if LEVELS.index(level) < LEVELS.index("high") else level
        reasons.append("cannot be rolled back")
    if kind in COLUMN_KINDS and kind != "add_column" and exists and not reasons:
        reasons.append("changes the shape of an existing table")
    return level, reasons


IRREVERSIBLE_KINDS = frozenset({"drop_table", "drop_schema"})
