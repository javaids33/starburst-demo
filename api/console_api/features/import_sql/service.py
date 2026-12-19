"""import_sql persistence and apply (jobs + DAG through the registry services)."""

from __future__ import annotations

import inspect
import re
import uuid
from typing import Any

from ...core.db import Jsonb
from . import parse as P


class NotFound(KeyError):
    pass


class Conflict(Exception):
    pass


class Unavailable(RuntimeError):
    pass


async def _call(fn: Any, *a: Any, **kw: Any) -> Any:
    res = fn(*a, **kw)
    return await res if inspect.isawaitable(res) else res


def _uid(v: Any) -> uuid.UUID:
    try:
        return v if isinstance(v, uuid.UUID) else uuid.UUID(str(v))
    except ValueError as e:
        raise NotFound(str(v)) from e


async def store_preview(
    ctx: Any, files: list[dict[str, str]], source_name: str | None, catalog: str | None, schema: str | None,
    user: str | None, extra_warnings: list[str] | None = None,
) -> dict[str, Any]:
    proposal = P.build_proposal(files, catalog, schema)
    proposal["warnings"] = [*(extra_warnings or []), *proposal["warnings"]]
    proposal["default_catalog"] = catalog
    proposal["default_schema"] = schema
    bid = uuid.uuid4()
    await ctx.db.execute(
        "INSERT INTO import_sql_batches (id, source_name, proposal, created_by) VALUES (%s, %s, %s, %s)",
        bid, source_name, Jsonb(proposal), user,
    )
    return {"batch_id": str(bid), "source_name": source_name, **proposal}


async def get_batch(db: Any, batch_id: Any) -> dict[str, Any]:
    row = await db.fetchrow("SELECT * FROM import_sql_batches WHERE id = %s", _uid(batch_id))
    if row is None:
        raise NotFound(str(batch_id))
    return row


def _renames(jobs: list[dict[str, Any]], renames: Any) -> dict[str, str]:
    if renames is None:
        renames = {}
    if not isinstance(renames, dict):
        raise ValueError("renames must be an object {old_name: new_name}")
    known = {j["name"] for j in jobs}
    unknown = sorted(set(renames) - known)
    if unknown:
        raise ValueError(f"renames reference unknown job(s): {', '.join(unknown)}")
    mapping = {j["name"]: str(renames.get(j["name"]) or j["name"]).strip() for j in jobs}
    for new in mapping.values():
        if not P.NAME_RE.match(new):
            raise ValueError(f"invalid job name {new!r}: use 1-128 letters, digits, '_', '-', '.'")
    if len(set(mapping.values())) != len(mapping):
        raise ValueError("job names must be unique after renames")
    return mapping


def _dag_name(batch: dict[str, Any], explicit: Any) -> str:
    if explicit:
        return str(explicit).strip()
    src = re.sub(r"[^a-z0-9]+", "_", str(batch.get("source_name") or "").lower()).strip("_")
    return f"import_{src or str(batch['id'])[:8]}"


async def check_writes_policy(ctx: Any, user: str | None, team: str | None, statements: list[Any]) -> None:
    """Same guard as POST /jobs and import_airflow: the team's workflow_rbac write grants."""
    if not team:
        return
    authz = ctx.registry.get("authz", "workflow_rbac")
    if authz is not None and not await _call(authz, user, "edit", {"type": "job", "team": team}):
        raise P.ImportError_(f"not allowed to edit jobs of team {team!r}")
    rbac = ctx.registry.service("workflow_rbac")
    if rbac is None:
        return
    res = await _call(rbac.check_writes, team, statements)
    if res:
        raise P.ImportError_(f"writes outside the team's grants: {res}" if res is not True else "writes outside grants")


async def apply(
    ctx: Any, batch_id: Any, renames: Any, user: str | None, team: str | None = None, dag_name: Any = None
) -> dict[str, Any]:
    batch = await get_batch(ctx.db, batch_id)
    if batch["applied"]:
        raise Conflict("batch was already applied")
    proposal = batch["proposal"]
    jobs, edges = proposal["jobs"], proposal["edges"]
    if not jobs:
        raise ValueError("the batch contains no jobs")
    mapping = _renames(jobs, renames)
    jobs_svc = ctx.registry.service("jobs")
    dags_svc = ctx.registry.service("dags")
    if jobs_svc is None or dags_svc is None:
        raise Unavailable("the jobs and dags services are required")
    for new in mapping.values():
        if await _call(jobs_svc.get_job, new) is not None:
            raise Conflict(f"a job named {new!r} already exists")
    for j in jobs:
        await check_writes_policy(ctx, user, team, j["statements"])
    claimed = await ctx.db.fetchrow(
        "UPDATE import_sql_batches SET applied = true WHERE id = %s AND NOT applied RETURNING id", batch["id"]
    )
    if claimed is None:
        raise Conflict("batch was already applied")
    created: list[dict[str, str]] = []
    try:
        for j in jobs:
            spec: dict[str, Any] = {
                "name": mapping[j["name"]], "statements": j["statements"], "owner": user, "created_by": user,
                "description": f"Imported from {j['path']}",
                "labels": {"imported_from": j["path"], "import_batch": str(batch["id"])},
            }
            if team:
                spec["team"] = team
            if proposal.get("default_catalog"):
                spec["catalog"] = proposal["default_catalog"]
            if proposal.get("default_schema"):
                spec["schema_name"] = proposal["default_schema"]
            jid = await _call(jobs_svc.create_job, spec)
            created.append({"name": mapping[j["name"]], "job_id": str(jid), "path": j["path"]})
        dag = None
        out_edges = [{"from": mapping[e["from"]], "to": mapping[e["to"]], "source": e["source"]} for e in edges]
        if len(created) > 1:
            name = _dag_name(batch, dag_name)
            nodes = [{"key": c["name"], "job_id": c["job_id"]} for c in created]
            did = await _call(
                dags_svc.create_or_replace_generated, name, nodes,
                [{"from": e["from"], "to": e["to"]} for e in out_edges], "import_sql",
            )
            dag = {"id": str(did), "name": name}
    except Exception as e:
        await ctx.db.execute("UPDATE import_sql_batches SET applied = false WHERE id = %s", batch["id"])
        if not created:
            raise
        msg = f"apply failed after creating job(s) {', '.join(c['name'] for c in created)}: {e}"
        if type(e).__name__ == "Conflict":
            raise Conflict(msg) from e
        if isinstance(e, ValueError):
            raise ValueError(msg) from e
        raise RuntimeError(msg) from e
    return {"batch_id": str(batch["id"]), "jobs": created, "dag": dag, "edges": out_edges}
