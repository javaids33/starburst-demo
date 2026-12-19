"""Pure BFS plus the reconcile step that applies propagated tags, provenance and suggestions."""

from __future__ import annotations

from collections import deque
from typing import Any

KEY = "sensitivity"
ACTOR = "gov_tag_propagation"
ORIGIN_SOURCES = ("manual", "ai", "imported")
EXACT = ("passthrough", "cast")
SEVERITY = {"pii": 3, "restricted": 2, "internal": 1, "public": 0}
DEFAULT_DEPTH = 6


def walk(
    origin: str, children: dict[str, list[tuple[str, str]]], max_depth: int
) -> tuple[dict[str, tuple[list[str], str]], dict[str, tuple[list[str], str]]]:
    """BFS downstream from `origin` (cycle-safe, depth-limited).

    Returns (exact, derived): dst -> (path including origin and dst, last transform). Exact columns are reached only
    through passthrough/cast edges and are walked further; derived ones (aggregate/derived edge, or any column
    downstream of one) are reported as a review candidate and not expanded.
    """
    exact: dict[str, tuple[list[str], str]] = {}
    derived: dict[str, tuple[list[str], str]] = {}
    seen = {origin}
    q: deque[tuple[str, list[str]]] = deque([(origin, [origin])])
    while q:
        cur, path = q.popleft()
        if len(path) - 1 >= max_depth:
            continue
        for dst, transform in children.get(cur, ()):
            if dst in seen:
                continue
            seen.add(dst)
            p = [*path, dst]
            if transform in EXACT:
                exact[dst] = (p, transform)
                q.append((dst, p))
            else:
                derived[dst] = (p, transform)
    return exact, derived


def stronger(a: str, b: str) -> str:
    return a if SEVERITY.get(a, -1) >= SEVERITY.get(b, -1) else b


async def get_settings(db: Any) -> dict[str, Any]:
    row = await db.fetchrow("SELECT strict, max_depth FROM gov_tag_propagation_settings WHERE id = 1")
    return {"strict": bool(row["strict"]), "max_depth": int(row["max_depth"])} if row else {
        "strict": False, "max_depth": DEFAULT_DEPTH}


async def reconcile(ctx: Any, tags: Any | None = None) -> dict[str, Any]:
    """Recompute propagated sensitivity tags from scratch (idempotent)."""
    db = ctx.db
    tags = tags or ctx.registry.get("service", "gov_tags")
    if tags is None:
        return {"skipped": "gov_tags unavailable"}
    cfg = await get_settings(db)

    edge_rows = await db.fetch(
        "SELECT src_table, src_col, dst_table, dst_col, transform FROM lineage_column_edges")
    children: dict[str, list[tuple[str, str]]] = {}
    for e in edge_rows:
        children.setdefault(f"{e['src_table']}.{e['src_col']}", []).append(
            (f"{e['dst_table']}.{e['dst_col']}", e["transform"]))

    sens = await db.fetch(
        "SELECT fqn, value, source FROM gov_tags_tags WHERE key = %s AND level = 'column'", KEY)
    by_fqn = {r["fqn"]: r for r in sens}
    origins = {r["fqn"]: r["value"] for r in sens if r["source"] in ORIGIN_SOURCES and r["value"] in SEVERITY}

    # desired[(dst, origin)] = (value, path, transform); review[(dst, origin)] likewise
    desired: dict[tuple[str, str], tuple[str, list[str], str]] = {}
    review: dict[tuple[str, str], tuple[str, list[str], str]] = {}
    for origin, value in origins.items():
        exact, derived = walk(origin, children, cfg["max_depth"])
        for dst, (path, tr) in exact.items():
            if dst != origin:
                desired[(dst, origin)] = (value, path, tr)
        for dst, (path, tr) in derived.items():
            if dst != origin:
                review[(dst, origin)] = (value, path, tr)

    # a column with its own (non-propagated) sensitivity tag is never a propagation target
    def own(fqn: str) -> bool:
        r = by_fqn.get(fqn)
        return bool(r and r["source"] != "propagated")

    desired = {k: v for k, v in desired.items() if not own(k[0])}
    review = {k: v for k, v in review.items() if not own(k[0])}

    existing = await db.fetch("SELECT fqn, origin_fqn FROM gov_tag_propagation_provenance WHERE key = %s", KEY)
    old_keys = {(r["fqn"], r["origin_fqn"]) for r in existing}
    for (fqn, origin) in old_keys - set(desired):
        await db.execute(
            "DELETE FROM gov_tag_propagation_provenance WHERE fqn = %s AND key = %s AND origin_fqn = %s",
            fqn, KEY, origin)
    for (fqn, origin), (_value, path, tr) in desired.items():
        await db.execute(
            "INSERT INTO gov_tag_propagation_provenance (fqn, key, origin_fqn, path, transform) "
            "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (fqn, key, origin_fqn) DO UPDATE "
            "SET path = EXCLUDED.path, transform = EXCLUDED.transform",
            fqn, KEY, origin, path, tr)

    # apply: strongest value per target column
    target_value: dict[str, str] = {}
    for (fqn, _o), (value, _p, _t) in desired.items():
        target_value[fqn] = stronger(value, target_value[fqn]) if fqn in target_value else value
    set_n = removed_n = 0
    for fqn, value in sorted(target_value.items()):
        cur = by_fqn.get(fqn)
        if cur and cur["source"] != "propagated":
            continue
        if cur and cur["value"] == value:
            continue
        if await tags.set_tag(fqn, KEY, value, source="propagated", actor=ACTOR):
            set_n += 1
    # removal: previously-propagated columns that no longer have any origin
    for fqn in {f for f, _ in old_keys} - set(target_value):
        cur = by_fqn.get(fqn)
        if cur and cur["source"] == "propagated":
            if await tags.delete_tag(fqn, KEY, actor=ACTOR):
                removed_n += 1
    # orphaned propagated tags with no provenance at all (e.g. provenance lost) are cleaned too
    for fqn, r in by_fqn.items():
        if r["source"] == "propagated" and fqn not in target_value and not any(f == fqn for f, _ in old_keys):
            if await tags.delete_tag(fqn, KEY, actor=ACTOR):
                removed_n += 1

    sugg_n = 0
    if not cfg["strict"]:
        best: dict[str, tuple[str, list[str], str, str]] = {}
        for (fqn, origin), (value, path, tr) in review.items():
            if fqn in target_value:
                continue
            if fqn not in best or SEVERITY[value] > SEVERITY[best[fqn][0]]:
                best[fqn] = (value, path, tr, origin)
        for fqn, (value, path, tr, origin) in sorted(best.items()):
            rationale = f"{tr} of {origin} ({value}); path: {' > '.join(path)}"
            if await tags.add_suggestion(fqn, KEY, value, "derived-review", None, rationale) is not None:
                sugg_n += 1
    return {"origins": len(origins), "propagated": len(target_value), "set": set_n, "removed": removed_n,
            "suggestions": sugg_n}
