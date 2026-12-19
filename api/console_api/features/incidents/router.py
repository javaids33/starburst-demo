import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin

from .service import KINDS, IncidentsService, _row

router = APIRouter(tags=["incidents"])


class SimulateBody(BaseModel):
    kind: str
    fqn: str | None = None
    severity: Literal["info", "warning", "critical"] = "warning"


class RuleBody(BaseModel):
    kind: str
    enabled: bool = True
    params: dict[str, Any] = Field(default_factory=dict)


class RulesBody(BaseModel):
    items: list[RuleBody]


@router.get("")
async def list_incidents(
    status: str | None = None,
    kind: str | None = None,
    fqn: str | None = None,
    severity: str | None = None,
    q: str | None = None,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    where, args = ["TRUE"], []
    if status:
        if status == "active":
            where.append("status <> 'resolved'")
        else:
            where.append("status = %s")
            args.append(status)
    for col, val in (("kind", kind), ("severity", severity)):
        if val:
            where.append(f"{col} = %s")
            args.append(val)
    if fqn:  # case-insensitive substring, so a schema or catalog prefix works
        where.append("position(lower(%s) in lower(coalesce(fqn, ''))) > 0")
        args.append(fqn)
    if q:
        where.append(
            "(position(lower(%s) in lower(title)) > 0 OR position(lower(%s) in lower(coalesce(fqn, ''))) > 0)"
        )
        args.extend([q, q])
    w = " AND ".join(where)
    rows = await ctx.db.fetch(
        f"SELECT * FROM incidents_incidents WHERE {w} "
        "ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, "
        "last_seen_at DESC, id DESC LIMIT %s OFFSET %s",
        *args, limit, offset,
    )
    total = await ctx.db.fetchval(f"SELECT count(*) FROM incidents_incidents WHERE {w}", *args)
    return {"items": [_row(r) for r in rows], "total": int(total or 0)}


@router.get("/rules")
async def get_rules(ctx: Ctx = Depends(get_ctx), _: str = Depends(require_admin)) -> dict[str, Any]:
    rows = await ctx.db.fetch("SELECT kind, enabled, params FROM incidents_rules ORDER BY kind")
    return {"items": rows, "total": len(rows)}


@router.put("/rules")
async def put_rules(
    body: RulesBody, ctx: Ctx = Depends(get_ctx), _: str = Depends(require_admin)
) -> dict[str, Any]:
    for r in body.items:
        if r.kind not in KINDS:
            raise HTTPException(422, f"unknown kind {r.kind}")
        await ctx.db.execute(
            "INSERT INTO incidents_rules (kind, enabled, params) VALUES (%s, %s, %s) "
            "ON CONFLICT (kind) DO UPDATE SET enabled = EXCLUDED.enabled, params = EXCLUDED.params",
            r.kind, r.enabled, Jsonb(r.params),
        )
    return await get_rules(ctx)


@router.post("/simulate")
async def simulate(
    body: SimulateBody, ctx: Ctx = Depends(get_ctx), _: str = Depends(require_admin)
) -> dict[str, Any]:
    if body.kind not in KINDS:
        raise HTTPException(422, f"unknown kind {body.kind}")
    svc = IncidentsService(ctx)
    return await svc.open(
        body.kind,
        f"Simulated {body.kind}" + (f" on {body.fqn}" if body.fqn else ""),
        body.severity,
        fqn=body.fqn,
        detail={"simulated": True},
        dedup_key=f"simulate:{body.kind}:{body.fqn or ''}",
        source_feature="incidents",
    )


@router.get("/{incident_id}")
async def get_incident(incident_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    row = await ctx.db.fetchrow("SELECT * FROM incidents_incidents WHERE id = %s", incident_id)
    if row is None:
        raise HTTPException(404, "incident not found")
    out = _row(row) or {}
    impact: list[Any] = []
    lineage = ctx.registry.get("service", "lineage")
    if lineage is not None and out.get("fqn"):
        try:
            res = lineage.downstream(out["fqn"], 5)
            if asyncio.iscoroutine(res):
                res = await res
            impact = list(res or [])
        except Exception:
            ctx.log.warning("lineage.downstream failed for %s", out["fqn"], exc_info=True)
    out["impact"] = impact
    run_id = (out.get("detail") or {}).get("run_id")
    related: list[dict[str, Any]] = []
    if run_id:
        rel = await ctx.db.fetch(
            "SELECT id, kind, severity, status, title, fqn FROM incidents_incidents "
            "WHERE detail->>'run_id' = %s AND id <> %s ORDER BY id LIMIT 50",
            str(run_id), incident_id,
        )
        related = [dict(r) for r in rel]
    out["related"] = related
    return out


@router.post("/{incident_id}/ack")
async def ack(
    incident_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    row = await IncidentsService(ctx).ack(incident_id, str(user))
    if row is None:
        raise HTTPException(404, "incident not found or not open")
    return row


@router.post("/{incident_id}/resolve")
async def resolve(
    incident_id: int, resolution: str = "resolved manually", ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    rows = await IncidentsService(ctx).resolve(id=incident_id, resolution=f"{resolution} ({user})")
    if not rows:
        raise HTTPException(404, "incident not found or already resolved")
    return rows[0]


