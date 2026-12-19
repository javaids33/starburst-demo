"""Apply an (optionally edited) preview: create jobs, a DAG and a schedule per Airflow DAG; record the batch."""

from __future__ import annotations

import inspect
import re
import uuid
from typing import Any

from ...core.db import Jsonb

SOURCE = "console-import_airflow"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}$")


class ImportError_(ValueError):
    """Invalid apply request (422)."""


class Conflict(Exception):
    """Name collision (409)."""


async def _maybe(v: Any) -> Any:
    return await v if inspect.isawaitable(v) else v


def validate_dags(dags: Any, prefix: str = "") -> list[dict[str, Any]]:
    if not isinstance(dags, list) or not dags:
        raise ImportError_("dags must be a non-empty list")
    if prefix and not re.fullmatch(r"[A-Za-z0-9_.\-]{1,40}", prefix):
        raise ImportError_("name_prefix must be 1-40 chars of letters, digits, '_', '-', '.'")
    out: list[dict[str, Any]] = []
    seen_dags: set[str] = set()
    seen_jobs: set[str] = set()
    for d in dags:
        if not isinstance(d, dict):
            raise ImportError_("each dag must be an object")
        name = prefix + str(d.get("name") or d.get("dag_id") or "")
        if not NAME_RE.match(name):
            raise ImportError_(f"invalid DAG name {name!r}")
        if name in seen_dags:
            raise ImportError_(f"duplicate DAG name {name!r}")
        seen_dags.add(name)
        jobs = d.get("jobs")
        if not isinstance(jobs, list) or not jobs:
            raise ImportError_(f"DAG {name!r} has no jobs")
        keys: set[str] = set()
        norm_jobs = []
        for j in jobs:
            if not isinstance(j, dict) or not j.get("task_id"):
                raise ImportError_(f"DAG {name!r}: every job needs a task_id")
            key = str(j["task_id"])
            if key in keys:
                raise ImportError_(f"DAG {name!r}: duplicate task_id {key!r}")
            keys.add(key)
            jname = prefix + str(j.get("name") or "")
            if not NAME_RE.match(jname):
                raise ImportError_(f"invalid job name {jname!r}")
            if jname in seen_jobs:
                raise ImportError_(f"duplicate job name {jname!r}")
            seen_jobs.add(jname)
            stmts = j.get("statements")
            if not isinstance(stmts, list) or not stmts:
                raise ImportError_(f"job {jname!r} has no statements")
            norm_jobs.append({**j, "task_id": key, "name": jname})
        edges = []
        for e in d.get("edges") or []:
            if not isinstance(e, dict) or e.get("from") not in keys or e.get("to") not in keys:
                raise ImportError_(f"DAG {name!r}: edge references an unknown task: {e!r}")
            edges.append({"from": e["from"], "to": e["to"]})
        out.append({**d, "name": name, "jobs": norm_jobs, "edges": edges})
    return out


async def check_writes_policy(ctx: Any, user: str | None, team: str | None, statements: list[dict[str, Any]]) -> None:
    authz = ctx.registry.get("authz", "workflow_rbac")
    if authz is not None and not await _maybe(authz(user, "edit", {"type": "job", "team": team})):
        raise PermissionError(f"not allowed to edit jobs of team {team!r}")
    rbac = ctx.registry.service("workflow_rbac")
    if rbac is None:
        return
    try:
        res = await _maybe(rbac.check_writes(team, statements))
    except ValueError as e:
        raise ImportError_(str(e)) from e
    if res:
        raise ImportError_(f"writes outside the team's grants: {res}" if res is not True else "writes outside grants")


async def apply(ctx: Any, body: dict[str, Any], user: str | None) -> dict[str, Any]:
    from ..dags import service as dags_service  # documented dependency: DAG CRUD

    prefix = str(body.get("name_prefix") or "")
    team = body.get("team")
    dags = validate_dags(body.get("dags"), prefix)
    jobs_svc = ctx.registry.service("jobs")
    if jobs_svc is None:
        raise RuntimeError("jobs service is not available")
    sched_svc = ctx.registry.service("schedules")

    conflicts = []
    for d in dags:
        if await dags_service.get_dag(ctx.db, d["name"]) is not None:
            conflicts.append(f"DAG {d['name']}")
        for j in d["jobs"]:
            if await _maybe(jobs_svc.get_job(j["name"])) is not None:
                conflicts.append(f"job {j['name']}")
    if conflicts:
        raise Conflict("already exists: " + ", ".join(conflicts))
    for d in dags:
        for j in d["jobs"]:
            await check_writes_policy(ctx, user, team, j["statements"])

    created_jobs: list[str] = []
    created_dags: list[str] = []
    created_scheds: list[str] = []
    results: list[dict[str, Any]] = []
    warnings: list[str] = []
    try:
        for d in dags:
            job_ids: dict[str, str] = {}
            for j in d["jobs"]:
                spec: dict[str, Any] = {
                    "name": j["name"],
                    "owner": user,
                    "team": team,
                    "description": f"Imported from Airflow DAG {d.get('dag_id', d['name'])}, task {j['task_id']}"
                    + (f" ({j['operator']})" if j.get("operator") else ""),
                    "labels": {
                        "imported_from": "airflow",
                        "airflow_dag": str(d.get("dag_id", d["name"])),
                        "airflow_task": j["task_id"],
                        **({"stub": "true"} if j.get("stub") else {}),
                    },
                    "statements": j["statements"],
                    "params": j.get("params") or {},
                    "created_by": user,
                }
                if isinstance(j.get("retries"), int) and not isinstance(j.get("retries"), bool):
                    spec["retries"] = j["retries"]
                jid = str(await _maybe(jobs_svc.create_job(spec)))
                created_jobs.append(jid)
                job_ids[j["task_id"]] = jid
            nodes = [{"key": j["task_id"], "job_id": job_ids[j["task_id"]]} for j in d["jobs"]]
            did = await dags_service.create_dag(
                ctx,
                {"name": d["name"], "owner": user, "team": team, "nodes": nodes, "edges": d["edges"],
                 "description": f"Imported from Airflow file {d.get('file', '?')}"},
                created_by=user,
            )
            created_dags.append(str(did))
            results.append({"name": d["name"], "dag_id": str(did), "job_ids": job_ids, "schedule_id": None,
                            "cron": d.get("cron")})
        for d, r in zip(dags, results, strict=True):
            cron = d.get("cron")
            if not cron:
                continue
            if sched_svc is None:
                warnings.append(f"DAG {d['name']}: schedules feature not installed; cron {cron!r} not created")
                continue
            enabled = bool(body.get("enable_schedules", True))
            row = await _maybe(sched_svc.upsert_for_target(
                "dag", r["dag_id"], cron, target_name=d["name"], owner=user, enabled=enabled
            ))
            sid = str(row["id"])
            created_scheds.append(sid)
            r["schedule_id"] = sid
    except BaseException:
        await rollback(ctx, created_scheds, created_dags, created_jobs)
        raise
    batch_id = str(uuid.uuid4())
    await ctx.db.execute(
        "INSERT INTO import_airflow_batches (id, created_by, source_files, dags, job_ids, dag_ids, schedule_ids, "
        "warnings) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        batch_id, user, [str(d.get("file")) for d in dags if d.get("file")], Jsonb(results),
        created_jobs, created_dags, created_scheds, Jsonb(warnings),
    )
    return {"batch_id": batch_id, "dags": results, "jobs": len(created_jobs), "schedules": len(created_scheds),
            "warnings": warnings}


async def rollback(ctx: Any, scheds: list[str], dag_ids: list[str], job_ids: list[str]) -> None:
    from ..dags import service as dags_service
    from ..jobs import service as jobs_service

    for sid in scheds:
        try:
            await ctx.db.execute("DELETE FROM schedules_schedules WHERE id = %s", sid)
        except Exception:  # noqa: BLE001
            ctx.log.warning("import_airflow rollback: schedule %s not removed", sid)
    for did in dag_ids:
        try:
            await dags_service.delete_dag(ctx, did)
        except Exception:  # noqa: BLE001
            ctx.log.warning("import_airflow rollback: dag %s not removed", did)
    for jid in job_ids:
        try:
            await jobs_service.delete_job(ctx, jid)
        except Exception:  # noqa: BLE001
            ctx.log.warning("import_airflow rollback: job %s not removed", jid)


async def list_batches(db: Any, limit: int = 100) -> list[dict[str, Any]]:
    return await db.fetch(
        "SELECT id, created_by, created_at, source_files, dags, job_ids, dag_ids, schedule_ids, warnings "
        "FROM import_airflow_batches ORDER BY created_at DESC LIMIT %s", limit,
    )
