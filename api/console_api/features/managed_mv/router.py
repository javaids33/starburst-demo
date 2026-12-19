"""/api/v1/managed_mv"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ...core.context import Ctx
from ...core.deps import current_user, effective_run_as, get_ctx, require_admin
from . import service, trust

router = APIRouter()

WAIT_MAX_S = 600.0


def _raise(e: Exception) -> None:
    if isinstance(e, service.MvError):
        raise HTTPException(422, str(e)) from e
    if isinstance(e, service.Conflict):
        raise HTTPException(409, str(e)) from e
    if isinstance(e, service.NotFound):
        raise HTTPException(404, f"managed MV not found: {e.args[0] if e.args else ''}") from e
    raise e


async def _existing(ctx: Ctx, mv_id: str) -> dict[str, Any]:
    d = await service.get_def(ctx.db, mv_id)
    if d is None:
        raise HTTPException(404, "managed MV not found")
    return d


async def _view(ctx: Ctx, d: dict[str, Any], deep: bool = False) -> dict[str, Any]:
    """MV row + last refresh + `trust`. `deep` also checks source snapshots against Trino (one query per source)."""
    out = service.shape(d)
    last = await ctx.db.fetchrow(
        "SELECT id, state, started_at, finished_at, rows_written, error FROM managed_mv_refreshes "
        "WHERE mv_id = %s ORDER BY id DESC LIMIT 1", d["id"],
    )
    ok = await ctx.db.fetchrow(
        "SELECT finished_at FROM managed_mv_refreshes WHERE mv_id = %s AND state = 'succeeded' "
        "ORDER BY id DESC LIMIT 1", d["id"],
    )
    out["last_refresh"] = last
    out["last_refreshed_at"] = ok["finished_at"] if ok else None
    changed: bool | None = None
    if deep:
        try:
            changed = bool((await service.staleness(ctx, d["id"])).get("sources_changed"))
        except Exception:
            changed = None
    t = await trust.build(ctx, d, out["fqn"], last, out["last_refreshed_at"], changed)
    out["trust"] = t
    out["trust_verdict"] = t["verdict"]
    out["next_refresh_at"] = t["next_refresh_at"]
    return out


@router.get("/mvs")
@router.get("/mvs/")
async def list_mvs(
    team: str | None = None, q: str | None = None, deep: bool = False,
    ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user),
) -> dict[str, Any]:
    rows = await ctx.db.fetch(
        "SELECT * FROM managed_mv_defs WHERE (%s::text IS NULL OR team = %s) "
        "AND (%s::text IS NULL OR name ILIKE '%%' || %s || '%%') ORDER BY catalog, schema_name, name",
        team, team, q, q,
    )
    sem = asyncio.Semaphore(5)

    async def one(r: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            return await _view(ctx, r, deep)

    items = list(await asyncio.gather(*(one(r) for r in rows)))
    return {"items": items, "total": len(items)}


@router.post("/mvs", status_code=201)
@router.post("/mvs/", status_code=201)
async def create(
    body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    spec = {k: v for k, v in body.items() if k not in ("id", "live_version", "job_id", "depends_on")}
    try:
        d = await service.create_mv(ctx, spec, created_by=str(user))
    except Exception as e:
        _raise(e)
    out = await _view(ctx, await service.require_def(ctx.db, d["id"]))
    if body.get("refresh"):
        out["run_id"] = await service.enqueue_refresh(ctx, d["id"], "api")
    return out


@router.get("/mvs/{mv_id}")
async def get_mv(
    mv_id: str, deep: bool = True, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    return await _view(ctx, await _existing(ctx, mv_id), deep)


@router.put("/mvs/{mv_id}")
@router.patch("/mvs/{mv_id}")
async def update(
    mv_id: str, body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    d = await _existing(ctx, mv_id)
    spec = {k: v for k, v in body.items() if k not in ("id", "live_version", "job_id", "depends_on")}
    try:
        await service.update_mv(ctx, d["id"], spec)
    except Exception as e:
        _raise(e)
    return await _view(ctx, await service.require_def(ctx.db, d["id"]))


@router.delete("/mvs/{mv_id}")
async def delete(
    mv_id: str, drop_objects: bool = True, ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)
) -> dict[str, Any]:
    d = await _existing(ctx, mv_id)
    await service.delete_mv(ctx, d["id"], drop_objects, str(user))
    return {"deleted": True, "fqn": service.view_fqn(d)}


@router.post("/mvs/{mv_id}/refresh", status_code=202)
async def refresh(
    mv_id: str,
    wait: bool = False,
    timeout_s: float = Query(120.0, ge=1, le=WAIT_MAX_S),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    d = await _existing(ctx, mv_id)
    try:
        run_as = effective_run_as(user, d.get("owner"), ctx.settings)
        run_id = await service.enqueue_refresh(ctx, d["id"], "manual", None, run_as)
    except Exception as e:
        if isinstance(e, RuntimeError):
            raise HTTPException(503, str(e)) from e
        _raise(e)
    out: dict[str, Any] = {"run_id": run_id, "fqn": service.view_fqn(d)}
    if wait:
        jobs = ctx.registry.service("jobs")
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout_s
        while loop.time() < end:
            run = await jobs.get_run(run_id) if jobs else None
            if run and run.get("state") in ("succeeded", "failed", "cancelled"):
                out.update(state=run["state"], error=run.get("error"))
                break
            await asyncio.sleep(0.5)
        else:
            out["state"] = "running"
    return out


@router.get("/mvs/{mv_id}/refreshes")
async def refreshes(
    mv_id: str, limit: int = Query(50, ge=1, le=500), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    d = await _existing(ctx, mv_id)
    rows = await ctx.db.fetch(
        "SELECT * FROM managed_mv_refreshes WHERE mv_id = %s ORDER BY id DESC LIMIT %s", d["id"], limit
    )
    items = [{**r, "job_run_id": str(r["job_run_id"]) if r.get("job_run_id") else None} for r in rows]
    return {"items": items, "total": len(items)}


@router.get("/mvs/{mv_id}/staleness")
async def get_staleness(
    mv_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    d = await _existing(ctx, mv_id)
    return await service.staleness(ctx, d["id"])


def _registry_candidates() -> list[Path]:
    out: list[Path] = []
    if os.environ.get("CONSOLE_REGISTRY_PATH"):
        out.append(Path(os.environ["CONSOLE_REGISTRY_PATH"]))
    rel = Path("deploy/seed/graph/registry.json")
    out += [p / rel for p in Path(__file__).resolve().parents]
    out += [Path("/app") / rel, Path("/seed/graph/registry.json"), Path("/deploy/seed/graph/registry.json")]
    return out


@router.post("/adopt-registry")
async def adopt_registry(
    body: dict[str, Any] | None = Body(None), ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)
) -> dict[str, Any]:
    body = body or {}
    entries = body.get("entries")
    if entries is None:
        path = next((p for p in _registry_candidates() if p.is_file()), None)
        if path is None:
            raise HTTPException(404, "registry.json not found; pass {\"entries\": [...]} or set CONSOLE_REGISTRY_PATH")
        entries = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(entries, list):
        raise HTTPException(422, "registry must be a list of entries")
    return await service.adopt_entries(ctx, entries, str(user))
