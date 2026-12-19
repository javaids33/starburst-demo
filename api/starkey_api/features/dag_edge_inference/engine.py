"""Pure suggestion logic for DAG edge inference (no I/O, unit-testable).

Inputs:
  nodes       [{key, job_id}]                  the DAG's current version
  edges       [{from, to}]                     the DAG's current version
  io_rows     [{job_id, fqn, direction, n}]    dag_edge_inference_job_io grouped; direction 'write'|'read';
                                               n = distinct queries
  dismissed   iterable of (from_key, to_key)

A suggestion A -> B means: job A writes table T and job B reads T (30 days), both nodes are in the DAG,
A and B are not already ordered (no path either way), and the edge would not close a cycle.
Confidence is the number of distinct queries of B that read a table A wrote.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from typing import Any


def _reachable(adj: Mapping[str, Iterable[str]], src: str, dst: str) -> bool:
    seen = {src}
    q: deque[str] = deque([src])
    while q:
        n = q.popleft()
        if n == dst:
            return True
        for m in adj.get(n, ()):
            if m not in seen:
                seen.add(m)
                q.append(m)
    return False


def suggest(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    io_rows: list[dict[str, Any]],
    dismissed: Iterable[tuple[str, str]] = (),
) -> list[dict[str, Any]]:
    """Return suggested edges, strongest first. Suggestions are accepted greedily so that the returned set
    together with the existing edges is acyclic."""
    keys_by_job: dict[str, list[str]] = defaultdict(list)
    job_of: dict[str, str] = {}
    for n in nodes:
        k = str(n["key"])
        j = str(n["job_id"]).lower()
        keys_by_job[j].append(k)
        job_of[k] = j

    adj: dict[str, set[str]] = defaultdict(set)
    for e in edges:
        adj[str(e["from"])].add(str(e["to"]))

    writers: dict[str, dict[str, int]] = defaultdict(dict)
    readers: dict[str, dict[str, int]] = defaultdict(dict)
    for r in io_rows:
        target = writers if r["direction"] == "write" else readers
        target[str(r["fqn"])][str(r["job_id"]).lower()] = int(r["n"])

    confidence: dict[tuple[str, str], int] = defaultdict(int)
    tables: dict[tuple[str, str], set[str]] = defaultdict(set)
    for fqn, rmap in readers.items():
        wmap = writers.get(fqn)
        if not wmap:
            continue
        for wj in wmap:
            for rj, rn in rmap.items():
                if wj == rj:
                    continue
                for a in keys_by_job.get(wj, ()):
                    for b in keys_by_job.get(rj, ()):
                        if a != b:
                            confidence[(a, b)] += rn
                            tables[(a, b)].add(fqn)

    skip = {(str(a), str(b)) for a, b in dismissed}
    out: list[dict[str, Any]] = []
    ranked = sorted(confidence.items(), key=lambda kv: (-kv[1], kv[0][0], kv[0][1]))
    for (a, b), conf in ranked:
        if (a, b) in skip:
            continue
        if _reachable(adj, a, b) or _reachable(adj, b, a):
            continue  # already ordered, or the edge would close a cycle
        adj[a].add(b)
        out.append(
            {
                "from": a,
                "to": b,
                "from_job_id": job_of[a],
                "to_job_id": job_of[b],
                "confidence": conf,
                "tables": sorted(tables[(a, b)]),
            }
        )
    return out
