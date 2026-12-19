"""Pure rules engine: classify one query_events row against the workload_classifier_rules list.

Rules are evaluated in (priority, id) order; the first enabled rule whose field matches wins.
No match -> workload_type 'unknown', criticality 'normal'. Queries never match on internal rows (the
watermark excludes them before this runs).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

WORKLOAD_TYPES = ("adhoc", "dashboard", "workflow", "prod_app", "unknown")
MATCH_FIELDS = ("source", "client_tag", "client_info", "user", "user_agent", "query_type")
MATCH_OPS = ("equals", "prefix", "regex", "contains")
CRITICALITIES = ("low", "normal", "high", "critical")
APP_TAG_PREFIX = "app:"


@dataclass(frozen=True)
class Classification:
    workload_type: str
    rule_id: int | None
    rule_name: str | None
    app_name: str | None
    criticality: str


def _tags(event: dict[str, Any]) -> list[str]:
    raw = event.get("client_tags")
    if raw is None:
        raw = event.get("client_tag")
    if isinstance(raw, str):
        return [raw]
    return [t for t in (raw or []) if isinstance(t, str)]


def _values(event: dict[str, Any], field: str) -> list[str]:
    """The string values a rule field can match. client_tag yields every tag (any may match)."""
    if field == "client_tag":
        return _tags(event)
    key = {
        "source": "source",
        "client_info": "client_info",
        "user": "user_name" if "user_name" in event else "user",
        "user_agent": "user_agent",
        "query_type": "query_type",
    }[field]
    v = event.get(key)
    return [v] if isinstance(v, str) else []


@lru_cache(maxsize=512)
def _compile(pattern: str) -> re.Pattern[str] | None:
    try:
        return re.compile(pattern)
    except re.error:
        return None


def matches(op: str, pattern: str, value: str) -> bool:
    if op == "equals":
        return value == pattern
    if op == "prefix":
        return value.startswith(pattern)
    if op == "contains":
        return pattern in value
    if op == "regex":
        rx = _compile(pattern)
        return rx is not None and rx.search(value) is not None
    return False


def rule_matches(rule: dict[str, Any], event: dict[str, Any]) -> bool:
    return any(matches(rule["match_op"], rule["pattern"], v) for v in _values(event, rule["match_field"]))


def app_name_of(event: dict[str, Any]) -> str | None:
    """app_name: tag app:<x>, else clientInfo JSON 'app', else source."""
    for tag in _tags(event):
        if tag.startswith(APP_TAG_PREFIX) and len(tag) > len(APP_TAG_PREFIX):
            return tag[len(APP_TAG_PREFIX) :]
    ci = event.get("client_info")
    if isinstance(ci, str) and ci.strip():
        try:
            parsed = json.loads(ci)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict) and isinstance(parsed.get("app"), str) and parsed["app"]:
            return parsed["app"]
    src = event.get("source")
    return src if isinstance(src, str) and src else None


def classify(rules: list[dict[str, Any]], event: dict[str, Any]) -> Classification:
    """First enabled rule (in priority, id order) that matches wins."""
    ordered = sorted(rules, key=lambda r: (r.get("priority", 0), r.get("id") or 0))
    app = app_name_of(event)
    for rule in ordered:
        if not rule.get("enabled", True):
            continue
        if rule_matches(rule, event):
            return Classification(
                workload_type=rule["workload_type"],
                rule_id=rule.get("id"),
                rule_name=rule.get("name"),
                app_name=app,
                criticality=rule.get("criticality") or "normal",
            )
    return Classification("unknown", None, None, app, "normal")


def validate_regex(pattern: str) -> str | None:
    """Error message when the pattern does not compile, else None."""
    try:
        re.compile(pattern)
    except re.error as e:
        return f"invalid regex: {e}"
    return None
