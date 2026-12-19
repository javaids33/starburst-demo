"""Validation and pure logic: group tree, selectors, selector matching (Trino semantics)."""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, Field, field_validator

POLICIES = ("fair", "weighted", "weighted_fair", "query_priority")
QUERY_TYPES = (
    "SELECT", "EXPLAIN", "DESCRIBE", "INSERT", "UPDATE", "MERGE", "DELETE", "ANALYZE",
    "DATA_DEFINITION", "ALTER_TABLE_EXECUTE", "EXECUTE",
)  # fmt: skip
MAX_DEPTH = 8
_MEM_RE = re.compile(r"^\d+(\.\d+)?(%|(B|kB|MB|GB|TB|PB))$")
_DUR_RE = re.compile(r"^\d+(\.\d+)?(ns|us|ms|s|m|h|d)$")
_NAME_RE = re.compile(r"^[A-Za-z0-9_.${}\-]+$")


def check_regex(pattern: str | None) -> str | None:
    """Error text for an unusable regex, else None (Python re approximates Java regex)."""
    if not pattern:
        return None
    try:
        re.compile(_java_to_py(pattern))
    except re.error as e:
        return f"invalid regex {pattern!r}: {e}"
    return None


def _java_to_py(pattern: str) -> str:
    # Java inline flags (?i) are at the start in practice; Python 3.12 requires that too.
    return pattern.replace("(?<", "(?P<") if re.search(r"\(\?<[A-Za-z]", pattern) else pattern


class GroupIn(BaseModel):
    id: int | None = None
    name: str = Field(min_length=1, max_length=250)
    soft_memory_limit: str | None = None
    hard_concurrency_limit: int = Field(ge=0, le=10_000_000)
    soft_concurrency_limit: int | None = Field(default=None, ge=0)
    max_queued: int = Field(ge=0, le=100_000_000)
    scheduling_policy: str | None = None
    scheduling_weight: int | None = Field(default=None, ge=1)
    jmx_export: bool | None = None
    soft_cpu_limit: str | None = None
    hard_cpu_limit: str | None = None
    children: list[GroupIn] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not _NAME_RE.match(v):
            raise ValueError("name may contain letters, digits, _ . - and ${USER}-style templates")
        return v

    @field_validator("soft_memory_limit")
    @classmethod
    def _mem(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        if not _MEM_RE.match(v):
            raise ValueError("soft_memory_limit must be a percentage (30%) or a size (10GB)")
        return v

    @field_validator("soft_cpu_limit", "hard_cpu_limit")
    @classmethod
    def _cpu(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        if not _DUR_RE.match(v):
            raise ValueError("cpu limit must be a duration such as 90s or 2h")
        return v

    @field_validator("scheduling_policy")
    @classmethod
    def _policy(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        if v not in POLICIES:
            raise ValueError(f"scheduling_policy must be one of {', '.join(POLICIES)}")
        return v


GroupIn.model_rebuild()


def validate_tree(roots: list[GroupIn]) -> list[str]:
    """Cross-field and structural problems for a whole tree (empty list = valid)."""
    errors: list[str] = []
    seen_ids: set[int] = set()

    def walk(nodes: list[GroupIn], path: str, depth: int) -> None:
        names: set[str] = set()
        for n in nodes:
            here = f"{path}.{n.name}" if path else n.name
            if n.name in names:
                errors.append(f"duplicate sibling name {here}")
            names.add(n.name)
            if depth >= MAX_DEPTH:
                errors.append(f"{here}: tree deeper than {MAX_DEPTH}")
                continue
            if n.id is not None:
                if n.id in seen_ids:
                    errors.append(f"{here}: id {n.id} used twice")
                seen_ids.add(n.id)
            if n.soft_concurrency_limit is not None and n.soft_concurrency_limit > n.hard_concurrency_limit:
                errors.append(f"{here}: soft_concurrency_limit exceeds hard_concurrency_limit")
            walk(n.children, here, depth + 1)

    if not roots:
        errors.append("at least one root group is required")
    walk(roots, "", 0)
    return errors


class SelectorIn(BaseModel):
    group_id: int
    priority: int = Field(ge=0, le=2**31)
    user_regex: str | None = Field(default=None, max_length=512)
    source_regex: str | None = Field(default=None, max_length=512)
    client_tags: list[str] = Field(default_factory=list)
    query_type: str | None = None

    @field_validator("user_regex", "source_regex")
    @classmethod
    def _re(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        err = check_regex(v)
        if err:
            raise ValueError(err)
        return v

    @field_validator("query_type")
    @classmethod
    def _qt(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        v = v.upper()
        if v not in QUERY_TYPES:
            raise ValueError(f"query_type must be one of {', '.join(QUERY_TYPES)}")
        return v

    @field_validator("client_tags")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        out = [t.strip() for t in v if isinstance(t, str) and t.strip()]
        return list(dict.fromkeys(out))


class SelectorPatch(BaseModel):
    group_id: int | None = None
    priority: int | None = Field(default=None, ge=0, le=2**31)
    user_regex: str | None = None
    source_regex: str | None = None
    client_tags: list[str] | None = None
    query_type: str | None = None


class SelectorTest(BaseModel):
    user: str | None = None
    source: str | None = None
    client_tags: list[str] = Field(default_factory=list)
    query_type: str | None = None


def parse_tags(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        val = json.loads(raw)
    except ValueError:
        return [raw]
    return [str(t) for t in val] if isinstance(val, list) else []


def dump_tags(tags: list[str]) -> str | None:
    return json.dumps(tags) if tags else None


def selector_row(r: dict[str, Any], paths: dict[int, str] | None = None) -> dict[str, Any]:
    gid = r["resource_group_id"]
    return {
        "id": r["id"],
        "group_id": gid,
        "group_path": (paths or {}).get(gid),
        "priority": r["priority"],
        "user_regex": r.get("user_regex"),
        "source_regex": r.get("source_regex"),
        "client_tags": parse_tags(r.get("client_tags")),
        "query_type": r.get("query_type"),
    }


def selector_matches(sel: dict[str, Any], probe: SelectorTest) -> bool:
    """Trino StaticSelector semantics: regexes match the whole value, all selector tags must be present."""
    if sel.get("user_regex"):
        if probe.user is None or not re.fullmatch(_java_to_py(sel["user_regex"]), probe.user):
            return False
    if sel.get("source_regex"):
        if probe.source is None or not re.fullmatch(_java_to_py(sel["source_regex"]), probe.source):
            return False
    tags = sel.get("client_tags") or []
    if tags and not set(tags).issubset(set(probe.client_tags)):
        return False
    qt = sel.get("query_type")
    return not (qt and (probe.query_type or "").upper() != qt.upper())


def pick_selector(selectors: list[dict[str, Any]], probe: SelectorTest) -> dict[str, Any] | None:
    """First match in Trino's order: priority descending, then id ascending."""
    for sel in sorted(selectors, key=lambda s: (-s["priority"], s["id"])):
        if selector_matches(sel, probe):
            return sel
    return None


def build_tree(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    nodes: dict[int, dict[str, Any]] = {}
    for r in rows:
        nodes[r["resource_group_id"]] = {
            "id": r["resource_group_id"],
            "name": r["name"],
            "soft_memory_limit": r.get("soft_memory_limit"),
            "hard_concurrency_limit": r["hard_concurrency_limit"],
            "soft_concurrency_limit": r.get("soft_concurrency_limit"),
            "max_queued": r["max_queued"],
            "scheduling_policy": r.get("scheduling_policy"),
            "scheduling_weight": r.get("scheduling_weight"),
            "jmx_export": r.get("jmx_export"),
            "soft_cpu_limit": r.get("soft_cpu_limit"),
            "hard_cpu_limit": r.get("hard_cpu_limit"),
            "children": [],
        }
    roots: list[dict[str, Any]] = []
    for r in sorted(rows, key=lambda x: x["resource_group_id"]):
        node = nodes[r["resource_group_id"]]
        parent = nodes.get(r["parent"]) if r.get("parent") is not None else None
        (parent["children"] if parent else roots).append(node)
    return roots


def group_paths(rows: list[dict[str, Any]]) -> dict[int, str]:
    by_id = {r["resource_group_id"]: r for r in rows}
    out: dict[int, str] = {}
    for gid in by_id:
        parts: list[str] = []
        cur: int | None = gid
        guard = 0
        while cur is not None and cur in by_id and guard < 32:
            parts.append(by_id[cur]["name"])
            cur = by_id[cur].get("parent")
            guard += 1
        out[gid] = ".".join(reversed(parts))
    return out


def rollup_status(rows: list[list[Any]], paths: dict[int, str]) -> list[dict[str, Any]]:
    """rows: [group_path, running, queued, recent]. Counts roll up to every ancestor path."""
    acc: dict[str, list[int]] = {p: [0, 0, 0] for p in paths.values()}
    for path, running, queued, recent in rows:
        parts = str(path or "").split(".") if path else []
        for i in range(1, len(parts) + 1):
            key = ".".join(parts[:i])
            cell = acc.setdefault(key, [0, 0, 0])
            cell[0] += int(running or 0)
            cell[1] += int(queued or 0)
            cell[2] += int(recent or 0)
    by_path = {p: gid for gid, p in paths.items()}
    return [
        {"path": p, "group_id": by_path.get(p), "running": c[0], "queued": c[1], "recent": c[2]}
        for p, c in sorted(acc.items())
    ]
