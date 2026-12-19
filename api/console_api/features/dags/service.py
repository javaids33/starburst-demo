"""DAG definitions (versioned CRUD) and run creation."""

from __future__ import annotations

import inspect
import uuid
from typing import Any

from psycopg.errors import UniqueViolation

from ...core.db import Jsonb
from .graph import DagError, layers, normalize_graph


class Conflict(Exception):
    pass


class NotFound(KeyError):
    pass


def _uid(v: Any) -> uuid.UUID:
    return v if isinstance(v, uuid.UUID) else uuid.UUID(str(v))


async def _maybe(v: Any) -> Any:
    return await v if inspect.isawaitable(v) else v


def jobs_service(ctx: Any) -> Any:
    svc = ctx.registry.service("jobs")
    if svc is None:
        raise DagError("the jobs service is not available")
    return svc


async def resolve_nodes(ctx: Any, nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Resolve every node's job (by id or name); unknown jobs -> DagError. Stores canonical job_id."""
    svc = jobs_service(ctx)
    out = []
    for n in nodes:
        ref = n.get("job_id") or n.get("job_name")
        job = await _maybe(svc.get_job(ref))
        if job is None:
            raise DagError(f"node {n['key']!r}: unknown job {ref!r}")
        item = {k: v for k, v in n.items() if k != "job_name"}
        item["job_id"] = str(job["id"])
        out.append(item)
    return out


def normalize_max_parallel(v: Any) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 100:
        raise DagError("max_parallel must be an integer between 1 and 100")
    return v


async def get_dag(db: Any, dag_id: Any) -> dict[str, Any] | None:
    """DAG row by uuid or name."""
    try:
        return await db.fetchrow("SELECT * FROM dags_dags WHERE id = %s", _uid(dag_id))
    except ValueError:
        return await db.fetchrow("SELECT * FROM dags_dags WHERE name = %s", str(dag_id))


async def get_version(db: Any, dag_id: Any, version: int) -> dict[str, Any] | None:
    return await db.fetchrow("SELECT * FROM dags_versions WHERE dag_id = %s AND version = %s", _uid(dag_id), version)


async def create_dag(ctx: Any, spec: dict[str, Any], created_by: str | None = None) -> str:
    name = str(spec.get("name") or "").strip()
    if not name:
        raise DagError("name is required")
    nodes, edges = normalize_graph(spec.get("nodes"), spec.get("edges"))
    nodes = await resolve_nodes(ctx, nodes)
    mp = normalize_max_parallel(spec.get("max_parallel", 4))
    did = uuid.uuid4()
    try:
        async with ctx.db.transaction() as tx:
            await tx.execute(
                "INSERT INTO dags_dags (id, name, owner, team, description, current_version, max_parallel, "
                "generated, generated_by) VALUES (%s, %s, %s, %s, %s, 1, %s, %s, %s)",
                did, name, spec.get("owner") or created_by, spec.get("team"), spec.get("description"), mp,
                bool(spec.get("generated")), spec.get("generated_by"),
            )
            await tx.execute(
                "INSERT INTO dags_versions (dag_id, version, nodes, edges, created_by) VALUES (%s, 1, %s, %s, %s)",
                did, Jsonb(nodes), Jsonb(edges), created_by,
            )
    except UniqueViolation as e:
        raise Conflict(f"a DAG named {name!r} already exists") from e
    return str(did)


async def update_dag(
    ctx: Any, dag_id: Any, spec: dict[str, Any], created_by: str | None = None, allow_generated: bool = False
) -> dict[str, Any]:
    """PUT semantics: always a new version (graph fields default to the current version's)."""
    dag = await get_dag(ctx.db, dag_id)
    if dag is None:
        raise NotFound(str(dag_id))
    if dag["generated"] and not allow_generated:
        raise Conflict("generated DAGs are managed by their owner and cannot be edited")
    cur = await get_version(ctx.db, dag["id"], dag["current_version"]) or {"nodes": [], "edges": []}
    nodes, edges = normalize_graph(spec.get("nodes", cur["nodes"]), spec.get("edges", cur["edges"]))
    nodes = await resolve_nodes(ctx, nodes)
    mp = normalize_max_parallel(spec["max_parallel"]) if "max_parallel" in spec else dag["max_parallel"]
    async with ctx.db.transaction() as tx:
        row = await tx.fetchrow("SELECT current_version FROM dags_dags WHERE id = %s FOR UPDATE", dag["id"])
        ver = row["current_version"] + 1
        await tx.execute(
            "INSERT INTO dags_versions (dag_id, version, nodes, edges, created_by) VALUES (%s, %s, %s, %s, %s)",
            dag["id"], ver, Jsonb(nodes), Jsonb(edges), created_by,
        )
        await tx.execute(
            "UPDATE dags_dags SET current_version = %s, max_parallel = %s, team = %s, description = %s, "
            "updated_at = now() WHERE id = %s",
            ver, mp, spec.get("team", dag["team"]), spec.get("description", dag["description"]), dag["id"],
        )
    return {"id": str(dag["id"]), "version": ver}


async def create_or_replace_generated(
    ctx: Any, name: str, nodes: list[dict[str, Any]], edges: list[dict[str, Any]], generated_by: str
) -> str:
    """Registry service entry point: create or update a generated DAG. No new version when nothing changed."""
    dag = await ctx.db.fetchrow("SELECT * FROM dags_dags WHERE name = %s", name)
    if dag is None:
        return await create_dag(
            ctx, {"name": name, "nodes": nodes, "edges": edges, "generated": True, "generated_by": generated_by},
            created_by=generated_by,
        )
    if not dag["generated"]:
        raise Conflict(f"DAG {name!r} exists and is not generated")
    cn, ce = normalize_graph(nodes, edges)
    cn = await resolve_nodes(ctx, cn)
    cur = await get_version(ctx.db, dag["id"], dag["current_version"])
    if cur and _canon(cur["nodes"], cur["edges"]) == _canon(cn, ce):
        return str(dag["id"])
    await update_dag(ctx, dag["id"], {"nodes": nodes, "edges": edges}, created_by=generated_by, allow_generated=True)
    return str(dag["id"])


def _canon(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> Any:
    def norm(n: dict[str, Any]) -> tuple[Any, ...]:
        return (n["key"], str(n.get("job_id")), n.get("job_version"), n.get("trigger_rule") or "all_success",
                bool(n.get("hold_until_fresh")), repr(sorted((n.get("params") or {}).items())))
    return (sorted(norm(n) for n in nodes), sorted((e["from"], e["to"]) for e in edges))


async def delete_dag(ctx: Any, dag_id: Any) -> bool:
    dag = await get_dag(ctx.db, dag_id)
    if dag is None:
        return False
    if dag["generated"]:
        raise Conflict("generated DAGs are managed by their owner and cannot be deleted")
    active = await ctx.db.fetchval("SELECT count(*) FROM dags_runs WHERE dag_id = %s AND state = 'running'", dag["id"])
    if active:
        raise Conflict("DAG has running runs; cancel them first")
    await ctx.db.execute("DELETE FROM dags_dags WHERE id = %s", dag["id"])
    return True


# ---------------------------------------------------------------- runs


def _selected(nodes: list[dict[str, Any]], only_nodes: list[str] | None) -> set[str] | None:
    if only_nodes is None:
        return None
    keys = {n["key"] for n in nodes}
    bad = sorted(set(only_nodes) - keys)
    if bad:
        raise DagError(f"only_nodes references unknown node(s): {', '.join(bad)}")
    if not only_nodes:
        raise DagError("only_nodes must not be empty")
    return set(only_nodes)


async def plan(ctx: Any, dag_id: Any, only_nodes: list[str] | None = None) -> dict[str, Any]:
    dag = await get_dag(ctx.db, dag_id)
    if dag is None:
        raise NotFound(str(dag_id))
    ver = await get_version(ctx.db, dag["id"], dag["current_version"])
    sel = _selected(ver["nodes"], only_nodes)
    by_key = {n["key"]: n for n in ver["nodes"]}
    lay = layers(ver["nodes"], ver["edges"])
    return {
        "dag_id": str(dag["id"]), "name": dag["name"], "version": dag["current_version"],
        "max_parallel": dag["max_parallel"],
        "layers": [[k for k in layer if sel is None or k in sel] for layer in lay if any(
            sel is None or k in sel for k in layer)],
        "skipped": sorted(set(by_key) - sel) if sel is not None else [],
    }


async def start_run(
    ctx: Any, dag_id: Any, trigger: str = "manual", params: dict[str, Any] | None = None,
    run_as: str | None = None, only_nodes: list[str] | None = None,
) -> str:
    """Create a running dag run with its node runs; the worker drives it from there."""
    dag = await get_dag(ctx.db, dag_id)
    if dag is None:
        raise NotFound(str(dag_id))
    ver = await get_version(ctx.db, dag["id"], dag["current_version"])
    nodes = ver["nodes"]
    sel = _selected(nodes, only_nodes)
    svc = jobs_service(ctx)
    names: dict[str, str | None] = {}
    for n in nodes:
        if sel is not None and n["key"] not in sel:
            continue
        job = await _maybe(svc.get_job(n["job_id"]))
        names[n["key"]] = job["name"] if job else None
    rid = uuid.uuid4()
    async with ctx.db.transaction() as tx:
        await tx.execute(
            "INSERT INTO dags_runs (id, dag_id, version, state, trigger, params, run_as) "
            "VALUES (%s, %s, %s, 'running', %s, %s, %s)",
            rid, dag["id"], dag["current_version"], trigger, Jsonb(params or {}),
            run_as or dag.get("owner") or ctx.settings.trino_user,
        )
        for n in nodes:
            skipped = sel is not None and n["key"] not in sel
            await tx.execute(
                "INSERT INTO dags_node_runs (dag_run_id, node_key, job_id, job_name, state, hold_reason, finished_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, CASE WHEN %s THEN now() END)",
                rid, n["key"], _uid(n["job_id"]), names.get(n["key"]), "skipped" if skipped else "pending",
                "skipped: not selected (only_nodes)" if skipped else None, skipped,
            )
    return str(rid)


async def get_run(ctx: Any, run_id: Any) -> dict[str, Any] | None:
    try:
        rid = _uid(run_id)
    except ValueError:
        return None
    run = await ctx.db.fetchrow(
        "SELECT v.*, r.params, r.run_as FROM dags_runs_v v JOIN dags_runs r ON r.id = v.run_id WHERE v.run_id = %s",
        rid,
    )
    if run is None:
        return None
    run["nodes"] = await ctx.db.fetch(
        "SELECT node_key, job_id, job_name, state, job_run_id, hold_reason, error, outputs, started_at, finished_at "
        "FROM dags_node_runs WHERE dag_run_id = %s ORDER BY node_key", rid,
    )
    return run
