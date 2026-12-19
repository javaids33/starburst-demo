"""Portable workflow definitions: build from local rows, hash, and apply back through the owning services.

Definitions reference jobs by name (never by uuid) so a mirror restores into a wiped database.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

JOB, DAG, MV = "job", "dag", "managed_mv"
TYPES = (JOB, DAG, MV)  # also the apply order: DAG nodes need their jobs, MV needs its job service

JOB_DEF_FIELDS = ("description", "team", "owner", "enabled", "retries", "retry_backoff_s", "timeout_s", "catalog",
                  "template_id", "labels")
MV_DEF_FIELDS = ("catalog", "schema_name", "name", "definition_sql", "refresh_mode", "incremental_key", "owner",
                 "team", "description", "keep_versions")


def canonical(definition: dict[str, Any]) -> str:
    return json.dumps(definition, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def content_hash(definition: dict[str, Any]) -> str:
    return hashlib.sha256(canonical(definition).encode("utf-8")).hexdigest()


def job_definition(job: dict[str, Any], ver: dict[str, Any]) -> dict[str, Any]:
    d: dict[str, Any] = {"name": job["name"]}
    for f in JOB_DEF_FIELDS:
        v = job.get(f)
        if v not in (None, {}, ""):
            d[f] = v
    if job.get("schema_name"):
        d["schema"] = job["schema_name"]
    d["statements"] = [dict(s) for s in ver["statements"]]
    d["params"] = ver.get("params") or {}
    d["session"] = ver.get("session") or {}
    return d


def dag_definition(dag: dict[str, Any], ver: dict[str, Any], job_names: dict[str, str]) -> dict[str, Any]:
    nodes = []
    for n in ver["nodes"]:
        n = dict(n)
        jid = n.pop("job_id", None)
        if jid is not None and not n.get("job_name"):
            n["job_name"] = job_names.get(str(jid), str(jid))
        nodes.append(n)
    d: dict[str, Any] = {"name": dag["name"], "max_parallel": dag["max_parallel"], "nodes": nodes,
                         "edges": [dict(e) for e in ver.get("edges") or []]}
    for f in ("description", "team", "owner"):
        if dag.get(f):
            d[f] = dag[f]
    return d


def mv_definition(mv: dict[str, Any]) -> dict[str, Any]:
    d = {f: mv.get(f) for f in MV_DEF_FIELDS if mv.get(f) not in (None, "")}
    return d


def mv_workflow_id(mv: dict[str, Any]) -> str:
    return f"{mv['catalog']}.{mv['schema_name']}.{mv['name']}".lower()


# ---------------------------------------------------------------- local state


async def local_definition(ctx: Any, wtype: str, workflow_id: str) -> dict[str, Any] | None:
    """Current local definition of a workflow, or None when it does not exist."""
    db = ctx.db
    if wtype == JOB:
        job = await db.fetchrow("SELECT * FROM jobs_jobs WHERE name = %s", workflow_id)
        if job is None:
            return None
        ver = await db.fetchrow("SELECT * FROM jobs_versions WHERE job_id = %s AND version = %s",
                                job["id"], job["current_version"])
        return job_definition(job, ver) if ver else None
    if wtype == DAG:
        dag = await db.fetchrow("SELECT * FROM dags_dags WHERE name = %s", workflow_id)
        if dag is None:
            return None
        ver = await db.fetchrow("SELECT * FROM dags_versions WHERE dag_id = %s AND version = %s",
                                dag["id"], dag["current_version"])
        return dag_definition(dag, ver, await job_names(ctx)) if ver else None
    if wtype == MV:
        parts = workflow_id.split(".")
        if len(parts) != 3:
            return None
        mv = await db.fetchrow(
            "SELECT * FROM managed_mv_defs WHERE catalog = %s AND schema_name = %s AND name = %s", *parts)
        return mv_definition(mv) if mv else None
    raise ValueError(f"unknown workflow_type {wtype!r}")


async def job_names(ctx: Any) -> dict[str, str]:
    rows = await ctx.db.fetch("SELECT id, name FROM jobs_jobs")
    return {str(r["id"]): r["name"] for r in rows}


# ---------------------------------------------------------------- apply


async def apply_definition(ctx: Any, wtype: str, definition: dict[str, Any], author: str | None,
                           exists: bool) -> dict[str, Any]:
    """Create or update the local workflow from a definition (always a new local version for jobs and DAGs)."""
    name = definition["name"]
    if wtype == JOB:
        from ..jobs import service as jobs

        spec = {k: v for k, v in definition.items()}
        if exists:
            spec.pop("name", None)
            for k in ("description", "team", "owner", "catalog", "template_id"):
                spec.setdefault(k, None)  # a field dropped in this version must clear locally too
            spec.setdefault("labels", {})
            if "schema" not in spec:
                spec["schema_name"] = None
            r = await jobs.update_job(ctx, name, spec, created_by=author)
            return {"action": "updated", "version": r["version"]}
        await jobs.create_job(ctx, spec, created_by=author)
        return {"action": "created", "version": 1}
    if wtype == DAG:
        from ..dags import service as dags

        spec = {k: v for k, v in definition.items()}
        if exists:
            r = await dags.update_dag(ctx, name, spec, created_by=author)
            return {"action": "updated", "version": r["version"]}
        await dags.create_dag(ctx, spec, created_by=author)
        return {"action": "created", "version": 1}
    if wtype == MV:
        from ..managed_mv import service as mvs

        spec = dict(definition)
        spec["schema"] = spec.pop("schema_name", None)
        if exists:
            mv = await ctx.db.fetchrow(
                "SELECT id FROM managed_mv_defs WHERE catalog = %s AND schema_name = %s AND name = %s",
                definition["catalog"], definition["schema_name"], definition["name"])
            await mvs.update_mv(ctx, mv["id"], spec)
            return {"action": "updated", "version": None}
        await mvs.create_mv(ctx, spec, created_by=author)
        return {"action": "created", "version": None}
    raise ValueError(f"unknown workflow_type {wtype!r}")
