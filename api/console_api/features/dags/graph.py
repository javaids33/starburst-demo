"""Pure graph helpers: structural validation, Kahn cycle detection, topological layers."""

from __future__ import annotations

from collections import deque
from typing import Any

MAX_NODES = 200
RULES = ("all_success", "all_done", "one_success")


class DagError(ValueError):
    """Invalid DAG definition (HTTP 422)."""


def find_cycle(keys: list[str], edges: list[tuple[str, str]]) -> list[str] | None:
    """Kahn's algorithm; returns a cycle path like ['a', 'b', 'c', 'a'] or None when acyclic."""
    indeg = {k: 0 for k in keys}
    out: dict[str, list[str]] = {k: [] for k in keys}
    for a, b in edges:
        out[a].append(b)
        indeg[b] += 1
    q = deque(k for k in keys if indeg[k] == 0)
    seen = 0
    while q:
        n = q.popleft()
        seen += 1
        for m in out[n]:
            indeg[m] -= 1
            if indeg[m] == 0:
                q.append(m)
    if seen == len(keys):
        return None
    left = {k for k in keys if indeg[k] > 0}
    # every leftover node has a leftover predecessor: walk predecessors until a node repeats
    pred: dict[str, str] = {}
    for a, b in edges:
        if a in left and b in left:
            pred.setdefault(b, a)
    cur = sorted(left)[0]
    path: list[str] = []
    pos: dict[str, int] = {}
    while cur not in pos:
        pos[cur] = len(path)
        path.append(cur)
        cur = pred[cur]
    cyc = path[pos[cur]:][::-1]
    return cyc + [cyc[0]]


def normalize_graph(nodes: Any, edges: Any) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Structural validation without touching jobs. Returns cleaned (nodes, edges)."""
    if not isinstance(nodes, list) or not nodes:
        raise DagError("a DAG needs at least one node")
    if len(nodes) > MAX_NODES:
        raise DagError(f"a DAG may have at most {MAX_NODES} nodes (got {len(nodes)})")
    edges = edges or []
    if not isinstance(edges, list):
        raise DagError("edges must be a list")
    clean: list[dict[str, Any]] = []
    keys: set[str] = set()
    for n in nodes:
        if not isinstance(n, dict):
            raise DagError("each node must be an object")
        key = str(n.get("key") or "").strip()
        if not key:
            raise DagError("every node needs a key")
        if key in keys:
            raise DagError(f"duplicate node key {key!r}")
        keys.add(key)
        rule = n.get("trigger_rule") or "all_success"
        if rule not in RULES:
            raise DagError(f"node {key!r}: trigger_rule must be one of {', '.join(RULES)}")
        jv = n.get("job_version")
        if jv is not None and (isinstance(jv, bool) or not isinstance(jv, int) or jv < 1):
            raise DagError(f"node {key!r}: job_version must be a positive integer or null")
        if not (n.get("job_id") or n.get("job_name")):
            raise DagError(f"node {key!r}: job_id (or job_name) is required")
        item: dict[str, Any] = {
            "key": key, "job_id": n.get("job_id"), "job_version": jv, "trigger_rule": rule,
            "hold_until_fresh": bool(n.get("hold_until_fresh", False)),
        }
        if n.get("job_name"):
            item["job_name"] = n["job_name"]
        if isinstance(n.get("params"), dict) and n["params"]:
            item["params"] = n["params"]
        clean.append(item)
    cedges: list[dict[str, str]] = []
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for e in edges:
        if not isinstance(e, dict):
            raise DagError("each edge must be an object {from, to}")
        a, b = str(e.get("from") or ""), str(e.get("to") or "")
        if a not in keys or b not in keys:
            raise DagError(f"edge {a!r} -> {b!r} references an unknown node")
        if a == b:
            raise DagError(f"self edge on node {a!r}")
        if (a, b) in seen:
            continue
        seen.add((a, b))
        pairs.append((a, b))
        cedges.append({"from": a, "to": b})
    cyc = find_cycle([n["key"] for n in clean], pairs)
    if cyc:
        raise DagError("cycle detected: " + " -> ".join(cyc))
    return clean, cedges


def parents_of(edges: list[dict[str, str]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for e in edges:
        out.setdefault(e["to"], []).append(e["from"])
    return out


def layers(nodes: list[dict[str, Any]], edges: list[dict[str, str]]) -> list[list[str]]:
    """Topological layers (nodes within a layer are independent)."""
    par = parents_of(edges)
    depth: dict[str, int] = {}
    order = [n["key"] for n in nodes]
    remaining = list(order)
    while remaining:
        progressed = False
        for k in list(remaining):
            ps = par.get(k, [])
            if all(p in depth for p in ps):
                depth[k] = 1 + max((depth[p] for p in ps), default=-1)
                remaining.remove(k)
                progressed = True
        if not progressed:
            raise DagError("cycle detected")
    out: list[list[str]] = [[] for _ in range(max(depth.values(), default=-1) + 1)]
    for k in order:
        out[depth[k]].append(k)
    return out
