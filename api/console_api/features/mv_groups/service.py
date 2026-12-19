"""mv_groups logic: closure derivation, DAG generation, stale-aware planning, hold reasons."""

from __future__ import annotations

import hashlib
import inspect
import logging
import re
from collections import deque
from typing import Any

from ...core.sqlsafe import fqn as make_fqn

log = logging.getLogger("console.mv_groups")

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")


class GroupError(ValueError):
    """Invalid request (HTTP 422)."""


class Conflict(Exception):
    """Duplicate (HTTP 409)."""


class NotFound(KeyError):
    """Unknown group or MV (HTTP 404)."""


async def _maybe(v: Any) -> Any:
    return await v if inspect.isawaitable(v) else v


def dag_name(name: str) -> str:
    return f"mvg_{name}"


def def_fqn(d: dict[str, Any]) -> str:
    return make_fqn(d["catalog"], d["schema_name"], d["name"])


# ------------------------------------------------------------------ closure


async def load_defs(ctx: Any) -> dict[int, dict[str, Any]]:
    rows = await ctx.db.fetch("SELECT * FROM managed_mv_defs")
    return {int(r["id"]): r for r in rows}


async def resolve_target(ctx: Any, ref: Any) -> dict[str, Any]:
    """MV def by numeric id or canonical fqn."""
    defs = await load_defs(ctx)
    if isinstance(ref, bool) or ref is None or ref == "":
        raise GroupError("target_mv is required (managed MV id or fqn)")
    if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
        d = defs.get(int(ref))
    else:
        want = str(ref).strip().lower()
        d = next((x for x in defs.values() if def_fqn(x) == want), None)
    if d is None:
        raise GroupError(f"unknown managed MV {ref!r}")
    return d


def closure(defs: dict[int, dict[str, Any]], target_id: int) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    """Upstream closure of the target (target included) in topological order plus (upstream, downstream) edges.

    Only depends_on entries that are managed MV views count; edges that would close a cycle are ignored.
    """
    by_fqn = {def_fqn(d): d for d in defs.values()}
    target = defs[target_id]
    nodes: dict[str, dict[str, Any]] = {}
    edges: set[tuple[str, str]] = set()
    q: deque[dict[str, Any]] = deque([target])
    while q:
        d = q.popleft()
        k = def_fqn(d)
        if k in nodes:
            continue
        nodes[k] = d
        for dep in d.get("depends_on") or []:
            up = by_fqn.get(str(dep).lower())
            if up is None or def_fqn(up) == k:
                continue
            edges.add((def_fqn(up), k))
            q.append(up)
    order = topo(list(nodes), sorted(edges))
    while len(order) != len(nodes):  # cycle: drop edges among the unresolved nodes until the graph is a DAG
        left = set(nodes) - set(order)
        bad = next(e for e in sorted(edges, reverse=True) if e[0] in left and e[1] in left)
        edges.discard(bad)
        log.warning("mv_groups: ignoring dependency %s -> %s (cycle)", bad[0], bad[1])
        order = topo(list(nodes), sorted(edges))
    return [nodes[k] for k in order], sorted(edges)


def topo(keys: list[str], edges: list[tuple[str, str]]) -> list[str]:
    """Kahn order, ties broken alphabetically. Nodes inside a cycle are omitted."""
    indeg = {k: 0 for k in keys}
    out: dict[str, list[str]] = {k: [] for k in keys}
    for a, b in edges:
        out[a].append(b)
        indeg[b] += 1
    ready = sorted(k for k in keys if indeg[k] == 0)
    res: list[str] = []
    while ready:
        n = ready.pop(0)
        res.append(n)
        for m in out[n]:
            indeg[m] -= 1
            if indeg[m] == 0:
                ready.append(m)
        ready.sort()
    return res


def fingerprint(mvs: list[dict[str, Any]], edges: list[tuple[str, str]], target_fqn: str, hold: bool) -> str:
    parts = [f"target={target_fqn}", f"hold={int(bool(hold))}"]
    for d in sorted(mvs, key=def_fqn):
        parts.append(f"{def_fqn(d)}|{d['id']}|{d.get('job_id')}|{d.get('updated_at')}")
    parts += [f"{a}>{b}" for a, b in edges]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:32]


def build_graph(
    mvs: list[dict[str, Any]], edges: list[tuple[str, str]], target_fqn: str, hold: bool
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    nodes = []
    for d in mvs:
        k = def_fqn(d)
        n: dict[str, Any] = {"key": k}
        if d.get("job_id") is not None:
            n["job_id"] = str(d["job_id"])
        else:
            n["job_name"] = f"mv.{k}"
        if k == target_fqn:
            n["hold_until_fresh"] = bool(hold)
        nodes.append(n)
    return nodes, [{"from": a, "to": b} for a, b in edges]


# ------------------------------------------------------------------ CRUD


def shape(g: dict[str, Any], target_fqn: str | None = None) -> dict[str, Any]:
    out = dict(g)
    out["dag_id"] = str(g["dag_id"]) if g.get("dag_id") else None
    out["dag_name"] = dag_name(g["name"])
    out["target_fqn"] = target_fqn
    return out


async def get_group(db: Any, ref: Any) -> dict[str, Any] | None:
    s = str(ref)
    if s.isdigit():
        return await db.fetchrow("SELECT * FROM mv_groups_groups WHERE id = %s", int(s))
    return await db.fetchrow("SELECT * FROM mv_groups_groups WHERE name = %s", s)


async def require_group(db: Any, ref: Any) -> dict[str, Any]:
    g = await get_group(db, ref)
    if g is None:
        raise NotFound(str(ref))
    return g


async def target_fqn_of(ctx: Any, g: dict[str, Any]) -> str | None:
    d = (await load_defs(ctx)).get(int(g["target_mv_id"]))
    return def_fqn(d) if d else None


async def create_group(ctx: Any, spec: dict[str, Any], user: str | None = None) -> dict[str, Any]:
    name = str(spec.get("name") or "").strip()
    if not NAME_RE.match(name):
        raise GroupError("name is required: letters, digits, '_', '-' or '.' (max 63 chars)")
    target = await resolve_target(ctx, spec.get("target_mv", spec.get("target_mv_id")))
    if await ctx.db.fetchval("SELECT 1 FROM mv_groups_groups WHERE name = %s", name):
        raise Conflict(f"a group named {name!r} already exists")
    row = await ctx.db.fetchrow(
        "INSERT INTO mv_groups_groups (name, target_mv_id, hold_until_fresh, owner, team, description) "
        "VALUES (%s, %s, %s, %s, %s, %s) RETURNING *",
        name, target["id"], bool(spec.get("hold_until_fresh", True)), spec.get("owner") or user,
        spec.get("team") or target.get("team"), spec.get("description"),
    )
    assert row is not None
    return await sync_group(ctx, row, force=True)


async def update_group(ctx: Any, ref: Any, spec: dict[str, Any]) -> dict[str, Any]:
    g = await require_group(ctx.db, ref)
    target_id = g["target_mv_id"]
    if spec.get("target_mv", spec.get("target_mv_id")) is not None:
        target_id = (await resolve_target(ctx, spec.get("target_mv", spec.get("target_mv_id"))))["id"]
    await ctx.db.execute(
        "UPDATE mv_groups_groups SET target_mv_id = %s, hold_until_fresh = %s, team = %s, description = %s, "
        "updated_at = now() WHERE id = %s",
        target_id, bool(spec.get("hold_until_fresh", g["hold_until_fresh"])), spec.get("team", g["team"]),
        spec.get("description", g["description"]), g["id"],
    )
    return await sync_group(ctx, await require_group(ctx.db, g["id"]), force=True)


async def delete_group(ctx: Any, ref: Any) -> bool:
    g = await get_group(ctx.db, ref)
    if g is None:
        return False
    await ctx.db.execute("DELETE FROM mv_groups_groups WHERE id = %s", g["id"])
    return True


# ------------------------------------------------------------------ DAG sync


async def sync_group(ctx: Any, g: dict[str, Any], force: bool = False) -> dict[str, Any]:
    """Regenerate the group's DAG when the MV closure fingerprint changed (or no DAG exists yet)."""
    defs = await load_defs(ctx)
    target = defs.get(int(g["target_mv_id"]))
    if target is None:
        return shape(g, None)  # target MV deleted: nothing to generate
    mvs, edges = closure(defs, int(target["id"]))
    tfqn = def_fqn(target)
    fp = fingerprint(mvs, edges, tfqn, g["hold_until_fresh"])
    if force or g["dag_id"] is None or g["defs_fingerprint"] != fp:
        dags = ctx.registry.service("dags")
        if dags is None:
            raise GroupError("the dags service is not available")
        nodes, dedges = build_graph(mvs, edges, tfqn, g["hold_until_fresh"])
        dag_id = await _maybe(dags.create_or_replace_generated(dag_name(g["name"]), nodes, dedges, "mv_groups"))
        row = await ctx.db.fetchrow(
            "UPDATE mv_groups_groups SET dag_id = %s, defs_fingerprint = %s, updated_at = now() WHERE id = %s "
            "RETURNING *", dag_id, fp, g["id"],
        )
        g = row or g
    return shape(g, tfqn)


async def sync_all(ctx: Any) -> int:
    n = 0
    for g in await ctx.db.fetch("SELECT * FROM mv_groups_groups ORDER BY id"):
        try:
            before = g["defs_fingerprint"]
            out = await sync_group(ctx, g)
            n += out.get("defs_fingerprint") != before
        except Exception:
            log.exception("mv_groups: sync of group %s failed", g["name"])
    return n


# ------------------------------------------------------------------ plan / refresh


async def plan(ctx: Any, ref: Any) -> dict[str, Any]:
    """Which MVs refresh (target + stale ancestors, and anything downstream of a refreshing MV) and which are fresh."""
    g = await require_group(ctx.db, ref)
    defs = await load_defs(ctx)
    target = defs.get(int(g["target_mv_id"]))
    if target is None:
        raise GroupError("the group's target MV no longer exists")
    mvs, edges = closure(defs, int(target["id"]))
    tfqn = def_fqn(target)
    mv_svc = ctx.registry.service("managed_mv")
    parents: dict[str, list[str]] = {}
    for a, b in edges:
        parents.setdefault(b, []).append(a)
    refresh: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    going: set[str] = set()
    for d in mvs:  # topological: parents decided first
        k = def_fqn(d)
        stale = True
        if mv_svc is not None:
            st = await _maybe(mv_svc.staleness(d["id"]))
            stale = bool(st.get("stale"))
        if k == tfqn and not stale and not any(p in going for p in parents.get(k, [])):
            refresh.append({"mv": k, "reason": "target (always refreshed)"})
            going.add(k)
        elif stale:
            refresh.append({"mv": k, "reason": "stale" if k != tfqn else "target is stale"})
            going.add(k)
        elif any(p in going for p in parents.get(k, [])):
            refresh.append({"mv": k, "reason": "upstream refreshing"})
            going.add(k)
        else:
            skipped.append({"mv": k, "reason": "skipped: fresh"})
    return {
        "group_id": g["id"], "target": tfqn, "order": [r["mv"] for r in refresh],
        "refresh": refresh, "skipped": skipped,
    }


async def refresh(ctx: Any, ref: Any, run_as: str | None = None, trigger: str = "api") -> dict[str, Any]:
    g = await require_group(ctx.db, ref)
    shaped = await sync_group(ctx, g)
    p = await plan(ctx, g["id"])
    dags = ctx.registry.service("dags")
    if dags is None or not shaped.get("dag_id"):
        raise GroupError("the dags service is not available")
    run_id = await _maybe(dags.run(shaped["dag_id"], trigger=trigger, only_nodes=p["order"], run_as=run_as))
    return {"run_id": str(run_id), "dag_id": shaped["dag_id"], "plan": p}


# ------------------------------------------------------------------ status (for the mv.detail panel)

ICONS = {
    "succeeded": "ok", "running": "running", "queued": "running", "pending": "pending", "failed": "failed",
    "upstream_failed": "failed", "held": "held", "skipped": "skipped",
}


async def _failure_text(ctx: Any, mv: dict[str, Any] | None, held_reason: str | None) -> str:
    err = None
    if mv is not None:
        err = await ctx.db.fetchval(
            "SELECT error FROM managed_mv_refreshes WHERE mv_id = %s AND state = 'failed' ORDER BY id DESC LIMIT 1",
            mv["id"],
        )
    if not err:
        m = re.search(r"failed in run \S+: (.*)$", held_reason or "", re.S)
        err = m.group(1) if m else "unknown error"
    return str(err)[:200]


def _node_reason(ns: dict[str, Any] | None) -> str | None:
    if not ns or ns["state"] not in ("held", "upstream_failed", "skipped"):
        return None
    reason = ns.get("hold_reason")
    # refresh() runs the DAG with only_nodes=plan order, so a skipped node is a fresh MV left out of the plan
    if ns["state"] == "skipped" and (not reason or reason.startswith("skipped: not selected")):
        return "skipped: fresh"
    return reason


async def status(ctx: Any, ref: Any) -> dict[str, Any]:
    """Upstream tree with the last DAG run's per-node state and the hold reason for the target."""
    g = await require_group(ctx.db, ref)
    defs = await load_defs(ctx)
    target = defs.get(int(g["target_mv_id"]))
    if target is None:
        raise GroupError("the group's target MV no longer exists")
    mvs, edges = closure(defs, int(target["id"]))
    tfqn = def_fqn(target)
    by_fqn = {def_fqn(d): d for d in mvs}
    run = None
    node_state: dict[str, dict[str, Any]] = {}
    if g["dag_id"]:
        run = await ctx.db.fetchrow(
            "SELECT run_id, state, started_at, finished_at FROM dags_runs_v WHERE dag_id = %s "
            "ORDER BY started_at DESC LIMIT 1", g["dag_id"],
        )
        if run:
            rows = await ctx.db.fetch(
                "SELECT node_key, state, hold_reason, finished_at FROM dags_node_runs_v WHERE run_id = %s",
                run["run_id"],
            )
            node_state = {r["node_key"]: r for r in rows}
    parents: dict[str, list[str]] = {}
    for a, b in edges:
        parents.setdefault(b, []).append(a)
    mv_svc = ctx.registry.service("managed_mv")
    nodes = []
    for d in mvs:
        k = def_fqn(d)
        ns = node_state.get(k)
        fresh: dict[str, Any] = {"stale": None, "last_refreshed_at": None}
        if mv_svc is not None:
            try:
                st = await _maybe(mv_svc.staleness(d["id"]))
                fresh = {"stale": bool(st.get("stale")), "last_refreshed_at": st.get("last_refreshed_at")}
            except Exception:
                log.exception("mv_groups: staleness of %s failed", k)
        last = await ctx.db.fetchrow(
            "SELECT state, finished_at, error FROM managed_mv_refreshes WHERE mv_id = %s ORDER BY id DESC LIMIT 1",
            d["id"],
        )
        nodes.append({
            **fresh,
            "last_refresh_state": last["state"] if last else None,
            "last_refresh_error": (last["error"] or "")[:200] if last and last["state"] == "failed" else None,
            "mv": k, "mv_id": d["id"], "state": ns["state"] if ns else None,
            "icon": ICONS.get(ns["state"], "pending") if ns else "idle",
            "parents": parents.get(k, []), "is_target": k == tfqn,
            "hold_reason": _node_reason(ns),
        })
    hold_reason = None
    tstate = node_state.get(tfqn)
    if tstate and tstate["state"] == "held":
        failed = next((p for p in parents.get(tfqn, []) if node_state.get(p, {}).get("state") in
                       ("failed", "upstream_failed")), None)
        if failed is None:
            failed = next((k for k, v in node_state.items() if v["state"] == "failed"), None)
        if failed:
            fn = node_state[failed]
            ts = fn["finished_at"].isoformat() if fn.get("finished_at") else "unknown time"
            hold_reason = f"held: upstream {failed} failed at {ts}: " + await _failure_text(
                ctx, by_fqn.get(failed), tstate["hold_reason"])
        else:
            hold_reason = tstate["hold_reason"]
    return {
        "group": shape(g, tfqn), "run": run and {**run, "run_id": str(run["run_id"])},
        "dag_id": str(g["dag_id"]) if g["dag_id"] else None,
        "nodes": nodes, "hold_reason": hold_reason,
    }


async def groups_for_mv(ctx: Any, mv_id: int) -> list[dict[str, Any]]:
    """Groups whose closure contains this MV (the mv.detail panel lists them)."""
    defs = await load_defs(ctx)
    out = []
    for g in await ctx.db.fetch("SELECT * FROM mv_groups_groups ORDER BY name"):
        if int(g["target_mv_id"]) not in defs:
            continue
        mvs, _ = closure(defs, int(g["target_mv_id"]))
        if any(int(d["id"]) == int(mv_id) for d in mvs):
            out.append(shape(g, def_fqn(defs[int(g["target_mv_id"])])))
    return out


class MvGroupsService:
    """Registered as service 'mv_groups'."""

    def __init__(self, ctx: Any):
        self.ctx = ctx

    async def plan(self, ref: Any) -> dict[str, Any]:
        return await plan(self.ctx, ref)

    async def refresh(self, ref: Any, run_as: str | None = None, trigger: str = "api") -> dict[str, Any]:
        return await refresh(self.ctx, ref, run_as, trigger)
