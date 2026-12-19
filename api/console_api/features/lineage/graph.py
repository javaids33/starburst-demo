"""Graph queries over the lineage tables."""

from __future__ import annotations

from typing import Any

MAX_DEPTH = 10
MAX_NODES = 500


def clamp_depth(depth: Any, default: int = 5) -> int:
    try:
        d = int(depth)
    except (TypeError, ValueError):
        d = default
    return max(1, min(MAX_DEPTH, d))


# edges reachable from %s in at most %s hops; `near`/`far` pick the walk direction.
_EDGE_WALK = """
WITH RECURSIVE walk(src, dst, edge_type, run_count, last_query_id, stale, distance, path, path_stale) AS (
    SELECT e.src, e.dst, e.edge_type, e.run_count, e.last_query_id, e.stale, 1, ARRAY[%(root)s, e.{far}], e.stale
    FROM lineage_edges e WHERE e.{near} = %(root_p)s
  UNION ALL
    SELECT e.src, e.dst, e.edge_type, e.run_count, e.last_query_id, e.stale, w.distance + 1, w.path || e.{far},
           w.path_stale OR e.stale
    FROM lineage_edges e JOIN walk w ON e.{near} = w.{far}
    WHERE w.distance < %(depth)s AND NOT (e.{far} = ANY(w.path))
)
SELECT src, dst, edge_type, run_count, last_query_id, stale, distance, path, path_stale FROM walk
""".replace("%(root)s", "%s").replace("%(root_p)s", "%s").replace("%(depth)s", "%s")


def edge_walk_sql(direction: str) -> str:
    if direction == "up":
        return _EDGE_WALK.format(near="dst", far="src")
    return _EDGE_WALK.format(near="src", far="dst")


def dir_far(direction: str) -> str:
    return "src" if direction == "up" else "dst"


async def walk_edges(db: Any, root: str, direction: str, depth: int) -> list[dict[str, Any]]:
    return await db.fetch(edge_walk_sql(direction), root, root, depth)


async def reachable(db: Any, root: str, direction: str, depth: int) -> list[dict[str, Any]]:
    """[{fqn, kind, distance, path}] nearest-first; cycle-safe.

    Distance prefers live paths: a stale edge (a view redefined so it no longer reads that table, or a write not
    seen for STALE_DAYS) only sets the distance of a node no live path reaches. Such nodes stay in the result
    (an infrequent pipeline is still a dependency) and carry `stale: true`."""
    depth = clamp_depth(depth)
    rows = await walk_edges(db, root, direction, depth)
    far = dir_far(direction)
    best: dict[str, dict[str, Any]] = {}
    for r in rows:
        f = r[far]
        if f == root:
            continue
        stale = bool(r.get("path_stale"))
        cur = best.get(f)
        if cur is None or (cur["stale"], cur["distance"]) > (stale, r["distance"]):
            best[f] = {"fqn": f, "distance": r["distance"], "path": list(r["path"]), "stale": stale}
    kinds = await node_kinds(db, list(best))
    out = [{"fqn": f, "kind": kinds.get(f, "table"), "distance": v["distance"], "path": v["path"],
            **({"stale": True} if v["stale"] else {})} for f, v in best.items()]
    out.sort(key=lambda x: (x["distance"], x["fqn"]))
    return out


async def node_kinds(db: Any, ids: list[str]) -> dict[str, str]:
    if not ids:
        return {}
    rows = await db.fetch("SELECT id, kind FROM lineage_nodes WHERE id = ANY(%s)", ids)
    return {r["id"]: r["kind"] for r in rows}


async def graph(db: Any, root: str, direction: str = "both", depth: int = 3, columns: bool = False) -> dict[str, Any]:
    depth = clamp_depth(depth, 3)
    dirs = ["up", "down"] if direction == "both" else [direction]
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}
    dist: dict[str, int] = {root: 0}
    for d in dirs:
        far = dir_far(d)
        for r in await walk_edges(db, root, d, depth):
            key = (r["src"], r["dst"], r["edge_type"])
            edges.setdefault(key, {k: r[k] for k in ("src", "dst", "edge_type", "run_count", "last_query_id", "stale")})
            for n in (r[far],):
                if n not in dist or r["distance"] < dist[n]:
                    dist[n] = r["distance"]
            for n in (r["src"], r["dst"]):
                dist.setdefault(n, r["distance"])
    ordered = sorted(dist, key=lambda n: (dist[n], n))
    truncated = len(ordered) > MAX_NODES
    keep = set(ordered[:MAX_NODES])
    elist = [e for e in edges.values() if e["src"] in keep and e["dst"] in keep]
    elist.sort(key=lambda e: (e["src"], e["dst"], e["edge_type"]))
    info: dict[str, dict[str, Any]] = {}
    if keep:
        for r in await db.fetch(
            "SELECT id, kind, last_write_at FROM lineage_nodes WHERE id = ANY(%s)", sorted(keep)
        ):
            info[r["id"]] = r
    nodes = [
        {"id": n, "kind": info.get(n, {}).get("kind", "table"), "last_write_at": info.get(n, {}).get("last_write_at")}
        for n in ordered[:MAX_NODES]
    ]
    out: dict[str, Any] = {"root": root, "nodes": nodes, "edges": elist, "truncated": truncated}
    if columns:
        out["column_edges"] = await db.fetch(
            "SELECT src_table, src_col, dst_table, dst_col, edge_type, transform, last_seen "
            "FROM lineage_column_edges WHERE src_table = ANY(%s) AND dst_table = ANY(%s) "
            "ORDER BY dst_table, dst_col, src_table, src_col",
            sorted(keep), sorted(keep),
        )
    return out


_COL_WALK = """
WITH RECURSIVE walk(t, c, distance, path) AS (
    SELECT e.{far_t}, e.{far_c}, 1, ARRAY[%s, e.{far_t} || '.' || e.{far_c}]
    FROM lineage_column_edges e WHERE e.{near_t} = %s AND e.{near_c} = %s
  UNION ALL
    SELECT e.{far_t}, e.{far_c}, w.distance + 1, w.path || (e.{far_t} || '.' || e.{far_c})
    FROM lineage_column_edges e JOIN walk w ON e.{near_t} = w.t AND e.{near_c} = w.c
    WHERE w.distance < %s AND NOT ((e.{far_t} || '.' || e.{far_c}) = ANY(w.path))
)
SELECT t, c, distance, path FROM walk
"""


async def column_walk(db: Any, table: str, column: str, direction: str, depth: int) -> list[dict[str, Any]]:
    depth = clamp_depth(depth)
    if direction == "up":
        sql = _COL_WALK.format(far_t="src_table", far_c="src_col", near_t="dst_table", near_c="dst_col")
    else:
        sql = _COL_WALK.format(far_t="dst_table", far_c="dst_col", near_t="src_table", near_c="src_col")
    root = f"{table}.{column}"
    rows = await db.fetch(sql, root, table, column, depth)
    best: dict[str, dict[str, Any]] = {}
    for r in rows:
        f = f"{r['t']}.{r['c']}"
        if f == root:
            continue
        if f not in best or r["distance"] < best[f]["distance"]:
            best[f] = {"fqn": f, "kind": "column", "distance": r["distance"], "path": list(r["path"])}
    return sorted(best.values(), key=lambda x: (x["distance"], x["fqn"]))
