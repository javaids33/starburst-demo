# ruff: noqa: E501
"""Test data rules: acceptance tests create users and objects with these prefixes.

The live rollups count test traffic like any other (the acceptance suite asserts on it). These rules are used after the
fact: POST /recompute purges test rows from rollups it cannot replay, and internal-load accounting skips test queries
that cleanup_test_data.py marked internal.

Prefixes in use (api/tests_acceptance): accept_ (users, schemas, objects), pm_ (platform_metrics users), test_,
scratch_, acc_ and acc5_ style (acc<digits>_), plus the `accept-...` sources of acceptance traffic.
`scripts/seed/cleanup_test_data.py` keeps the same list (a unit test compares the two).

The regexes are POSIX-compatible: the same text works in Postgres (`~*`) and Python (re.IGNORECASE)."""

from __future__ import annotations

import re
from typing import Any

PREFIXES = ("accept", r"acc\d*", "pm", "test", "scratch")
_P = "(" + "|".join(PREFIXES) + ")"
USER_RE = rf"^{_P}[_-]"  # a user, owner or team
NAME_RE = rf"^(team_)?{_P}[_-]"  # a schema, catalog or object name
SEG_RE = rf"(^|\.)(team_)?{_P}[_-]"  # any dot-segment of an fqn
TEAM_RE = rf"^({_P}[_-]|acceptance|test$)"
SRC_RE = r"(^|[-_])accept(ance)?([-_]|$)"  # client source of acceptance traffic

_USER = re.compile(USER_RE, re.IGNORECASE)
_SEG = re.compile(SEG_RE, re.IGNORECASE)
_SRC = re.compile(SRC_RE, re.IGNORECASE)
_TEAM = re.compile(TEAM_RE, re.IGNORECASE)


def is_test_user(name: str | None) -> bool:
    return bool(name) and _USER.search(name or "") is not None


def is_test_team(name: str | None) -> bool:
    return bool(name) and _TEAM.search(name or "") is not None


def is_test_fqn(fqn: str | None) -> bool:
    """True when any dot-segment of a (catalog.)schema.table name carries a test prefix."""
    return bool(fqn) and _SEG.search((fqn or "").replace('"', "")) is not None


def is_test_source(source: str | None) -> bool:
    return bool(source) and _SRC.search(source or "") is not None


def is_test_event(row: dict[str, Any]) -> bool:
    """A query_events row that must not be counted: internal, or from a test user / source, or touching only test objects."""
    if row.get("internal") or is_test_user(row.get("user_name")) or is_test_source(row.get("source")):
        return True
    touched = [t for t in (row.get("tables") or row.get("input_tables") or []) if t]
    if touched:
        return all(is_test_fqn(t) for t in touched)
    return is_test_fqn(row.get("output_table"))
