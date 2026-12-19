"""/api/v1/jobs"""

from __future__ import annotations

import inspect
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ...core.context import Ctx
from ...core.deps import current_user, effective_run_as, get_ctx
from . import engine, service
from .params import ParamError

router = APIRouter()


def _raise(e: Exception) -> None:
    if isinstance(e, (service.JobError, ParamError)):
        raise HTTPException(422, str(e)) from e
    if isinstance(e, service.Conflict):
        raise HTTPException(409, str(e)) from e
    if isinstance(e, service.NotFound):
        raise HTTPException(404, f"not found: {e.args[0] if e.args else ''}") from e
    raise e


async def _authz(ctx: Ctx, user: str, action: str, team: str | None) -> None:
    fn = ctx.registry.get("authz", "workflow_rbac")
    if fn is None:
        return
    ok = fn(user, action, {"type": "job", "team": team})
    if inspect.isawaitable(ok):
        ok = await ok
    if not ok:
        raise HTTPException(403, f"not allowed to {action} jobs of team {team!r}")


async def _check_writes(ctx: Ctx, team: str | None, statements: list[dict[str, Any]] | None) -> None:
    svc = ctx.registry.service("workflow_rbac")
    if svc is None or not statements:
        return
    try:
        res = svc.check_writes(team, statements)
        if inspect.isawaitable(res):
            res = await res
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if res and res is not True:
        raise HTTPException(422, {"message": "writes outside the team's grants", "violations": res})
    if res is True:
        raise HTTPException(422, "writes outside the team's grants")


async def _lint(
    ctx: Ctx, statements: list[dict[str, Any]] | None, catalog: str | None, schema: str | None
) -> list[Any]:
    svc = ctx.registry.service("sql_lint")
    if svc is None or not statements:
        return []
    try:
        res = svc.check([s.get("sql") for s in statements if s.get("kind") == "sql"], catalog, schema)
        if inspect.isawaitable(res):
            res = await res
    except Exception:
        ctx.log.warning("sql_lint check failed", exc_info=True)
        return []
    if isinstance(res, dict):
        # sql_lint.check returns {"diagnostics": [...], "io": [...]}; legacy shape was {"warnings": [...]}
        res = res.get("diagnostics", res.get("warnings", []))
    return list(res or [])


async def _job_view(ctx: Ctx, job: dict[str, Any], version: dict[str, Any] | None = None) -> dict[str, Any]:
    v = version or await service.get_version(ctx.db, job["id"], job["current_version"]) or {}
    last = await ctx.db.fetchrow(
        "SELECT id, state, finished_at FROM jobs_runs WHERE job_id = %s ORDER BY queued_at DESC LIMIT 1", job["id"]
    )
    return {
        **job, "id": str(job["id"]),
        "statements": v.get("statements") or [], "params": v.get("params") or {}, "session": v.get("session") or {},
        "last_run": last and {**last, "id": str(last["id"])},
    }


@router.get("/jobs")
@router.get("/jobs/")
async def list_jobs(
    team: str | None = None, q: str | None = None, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    rows = await ctx.db.fetch(
        "SELECT j.*, (SELECT state FROM jobs_runs r WHERE r.job_id = j.id "
        "ORDER BY queued_at DESC LIMIT 1) AS last_state "
        "FROM jobs_jobs j WHERE (%s::text IS NULL OR team = %s) "
        "AND (%s::text IS NULL OR name ILIKE '%%' || %s || '%%') ORDER BY name",
        team, team, q, q,
    )
    items = [{**r, "id": str(r["id"])} for r in rows]
    return {"items": items, "total": len(items)}


@router.post("/jobs", status_code=201)
@router.post("/jobs/", status_code=201)
async def create(
    body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    try:
        spec = service.normalize_spec(body)
    except service.JobError as e:
        _raise(e)
    spec.setdefault("owner", str(user))
    # generated jobs belong to their generator, not to API callers
    spec["generated"] = False
    spec.pop("generated_by", None)
    await _authz(ctx, user, "edit", spec.get("team"))
    await _check_writes(ctx, spec.get("team"), spec.get("statements"))
    try:
        jid = await service.create_job(ctx, spec, created_by=str(user))
    except Exception as e:
        _raise(e)
    job = await service.get_job(ctx.db, jid)
    out = await _job_view(ctx, job)  # type: ignore[arg-type]
    out["warnings"] = await _lint(ctx, spec["statements"], spec.get("catalog"), spec.get("schema_name"))
    return out


async def _existing(ctx: Ctx, job_id: str) -> dict[str, Any]:
    job = await service.get_job(ctx.db, job_id)
    if job is None:
        raise HTTPException(404, "job not found")
    return job


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    return await _job_view(ctx, await _existing(ctx, job_id))


@router.put("/jobs/{job_id}")
async def put_job(
    job_id: str, body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    job = await _existing(ctx, job_id)
    if job["generated"]:
        raise HTTPException(409, "generated jobs are managed by their owner and cannot be edited")
    body = {k: v for k, v in body.items() if k not in ("generated", "generated_by", "id", "current_version")}
    await _authz(ctx, user, "edit", body.get("team", job["team"]))
    try:
        spec = service.normalize_spec(body, partial=True)
        # PUT always cuts a new version, from the supplied or current content
        cur = await service.get_version(ctx.db, job["id"], job["current_version"]) or {}
        spec.setdefault("statements", cur.get("statements") or [])
        spec.setdefault("params", cur.get("params") or {})
        spec.setdefault("session", cur.get("session") or {})
    except Exception as e:
        _raise(e)
    await _check_writes(ctx, spec.get("team", job["team"]), spec["statements"])
    try:
        res = await service.update_job(ctx, job["id"], spec, created_by=str(user))
    except Exception as e:
        _raise(e)
    job = await _existing(ctx, str(job["id"]))
    out = await _job_view(ctx, job)
    out["version"] = res["version"]
    out["warnings"] = await _lint(ctx, spec["statements"], job.get("catalog"), job.get("schema_name"))
    return out


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    job = await _existing(ctx, job_id)
    await _authz(ctx, user, "edit", job["team"])
    try:
        await service.delete_job(ctx, job["id"])
    except Exception as e:
        _raise(e)
    return {"deleted": True, "id": str(job["id"])}


@router.get("/jobs/{job_id}/versions")
async def versions(job_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    job = await _existing(ctx, job_id)
    rows = await ctx.db.fetch(
        "SELECT job_id, version, created_by, created_at, jsonb_array_length(statements) AS statement_count "
        "FROM jobs_versions WHERE job_id = %s ORDER BY version DESC", job["id"],
    )
    items = [{**r, "job_id": str(r["job_id"]), "current": r["version"] == job["current_version"]} for r in rows]
    return {"items": items, "total": len(items)}


@router.get("/jobs/{job_id}/versions/{version}")
async def one_version(
    job_id: str, version: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    job = await _existing(ctx, job_id)
    v = await service.get_version(ctx.db, job["id"], version)
    if v is None:
        raise HTTPException(404, "version not found")
    return {**v, "job_id": str(v["job_id"])}


@router.post("/jobs/{job_id}/rollback")
async def rollback(
    job_id: str, body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    job = await _existing(ctx, job_id)
    if job["generated"]:
        raise HTTPException(409, "generated jobs are managed by their owner and cannot be edited")
    try:
        version = int(body.get("version"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise HTTPException(422, "version (int) is required") from None
    await _authz(ctx, user, "edit", job["team"])
    old = await service.get_version(ctx.db, job["id"], version)
    if old is None:
        raise HTTPException(404, "version not found")
    await _check_writes(ctx, job["team"], old["statements"])
    try:
        res = await service.rollback(ctx, job["id"], version, created_by=str(user))
    except Exception as e:
        _raise(e)
    return {**res, "rolled_back_to": version}


@router.post("/jobs/{job_id}/run", status_code=202)
async def run_job(
    job_id: str, body: dict[str, Any] | None = Body(default=None), ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    body = body or {}
    job = await _existing(ctx, job_id)
    await _authz(ctx, user, "run", job["team"])
    run_as = effective_run_as(user, body.get("run_as"), ctx.settings)
    try:
        rid = await service.enqueue_run(ctx, job["id"], "manual", body.get("params") or {}, run_as)
    except Exception as e:
        _raise(e)
    return {"run_id": rid, "state": "queued"}


@router.get("/runs")
@router.get("/runs/")
async def list_runs(
    job_id: str | None = None, state: str | None = None, limit: int = Query(100, ge=1, le=1000), offset: int = 0,
    ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user),
) -> dict[str, Any]:
    jid = None
    if job_id:
        job = await service.get_job(ctx.db, job_id)
        if job is None:
            return {"items": [], "total": 0}
        jid = job["id"]
    where = "(%s::uuid IS NULL OR job_id = %s) AND (%s::text IS NULL OR state = %s)"
    rows = await ctx.db.fetch(
        f"SELECT * FROM jobs_runs_v WHERE {where} ORDER BY queued_at DESC LIMIT %s OFFSET %s",
        jid, jid, state, state, limit, offset,
    )
    total = await ctx.db.fetchval(f"SELECT count(*) FROM jobs_runs_v WHERE {where}", jid, jid, state, state)
    items = [{**r, "run_id": str(r["run_id"]), "job_id": str(r["job_id"])} for r in rows]
    return {"items": items, "total": int(total or 0)}


@router.get("/runs/{run_id}")
async def get_run(run_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    run = await service.get_run(ctx, run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    return {**run, "id": str(run["id"]), "job_id": str(run["job_id"])}


@router.post("/runs/{run_id}/cancel")
async def cancel(run_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    run = await service.get_run(ctx, run_id, statements=False)
    if run is None:
        raise HTTPException(404, "run not found")
    await _authz(ctx, user, "run", run["team"])
    state = await engine.cancel_run(ctx, run["id"])
    if state is None:
        raise HTTPException(409, f"run already {run['state']}")
    return {"id": str(run["id"]), "state": state}
