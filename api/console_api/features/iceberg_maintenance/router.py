"""/api/v1/iceberg_maintenance: policy CRUD and per-action results."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from ...core.context import Ctx
from ...core.db import Jsonb
from ...core.deps import current_user, get_ctx, is_admin
from . import policy as P

router = APIRouter()


class PolicyIn(BaseModel):
    table_fqn: str
    optimize_cron: str | None = None
    expire_cron: str | None = None
    orphan_cron: str | None = None
    retention_days: int = P.DEFAULT_RETENTION_DAYS
    enabled: bool = True


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError as e:
        raise HTTPException(404, "policy not found") from e


def _raise(e: Exception) -> None:
    if isinstance(e, P.PolicyConflict):
        raise HTTPException(409, str(e)) from e
    if isinstance(e, P.ServiceUnavailable):
        raise HTTPException(503, str(e)) from e
    if isinstance(e, ValueError):  # PolicyError, jobs JobError, schedules ScheduleError
        raise HTTPException(422, str(e)) from e
    raise e


def _validated(body: PolicyIn, ctx: Ctx, user: str) -> dict[str, Any]:
    try:
        return {
            "table_fqn": P.canonical_table(body.table_fqn),
            "optimize_cron": P.validate_cron(body.optimize_cron),
            "expire_cron": P.validate_cron(body.expire_cron),
            "orphan_cron": P.validate_cron(body.orphan_cron),
            "retention_days": P.check_retention(body.retention_days, is_admin=is_admin(user, ctx.settings)),
            "enabled": bool(body.enabled),
        }
    except ValueError as e:
        _raise(e)
        raise  # pragma: no cover


async def _get_policy(ctx: Ctx, pid: str) -> dict[str, Any]:
    row = await ctx.db.fetchrow("SELECT * FROM iceberg_maintenance_policies WHERE id = %s", _uuid(pid))
    if row is None:
        raise HTTPException(404, "policy not found")
    return row


def _may_change(ctx: Ctx, row: dict[str, Any], user: str) -> None:
    if str(row.get("owner") or "") != str(user) and not is_admin(user, ctx.settings):
        raise HTTPException(403, "only the policy owner or an admin can change this policy")


@router.get("/policies")
async def list_policies(
    table: str | None = None, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user),
) -> dict[str, Any]:
    if table:
        try:
            table = P.canonical_table(table)
        except ValueError as e:
            _raise(e)
        rows = await ctx.db.fetch("SELECT * FROM iceberg_maintenance_policies WHERE table_fqn = %s", table)
    else:
        rows = await ctx.db.fetch("SELECT * FROM iceberg_maintenance_policies ORDER BY table_fqn")
    return {"items": rows, "total": len(rows)}


@router.post("/policies", status_code=201)
async def create_policy(
    body: PolicyIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user),
) -> dict[str, Any]:
    data = _validated(body, ctx, user)
    if await ctx.db.fetchval("SELECT 1 FROM iceberg_maintenance_policies WHERE table_fqn = %s", data["table_fqn"]):
        raise HTTPException(409, f"a maintenance policy already exists for {data['table_fqn']}")
    pid = uuid.uuid4()
    await ctx.db.execute(
        "INSERT INTO iceberg_maintenance_policies (id, table_fqn, optimize_cron, expire_cron, orphan_cron, "
        "retention_days, enabled, job_ids, schedule_ids, owner) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        pid, data["table_fqn"], data["optimize_cron"], data["expire_cron"], data["orphan_cron"],
        data["retention_days"], data["enabled"], Jsonb({}), Jsonb({}), str(user),
    )
    try:
        job_ids, schedule_ids = await P.apply(ctx, data, str(user))
    except Exception as e:
        await ctx.db.execute("DELETE FROM iceberg_maintenance_policies WHERE id = %s", pid)
        _raise(e)
        raise  # pragma: no cover
    await ctx.db.execute(
        "UPDATE iceberg_maintenance_policies SET job_ids = %s, schedule_ids = %s, updated_at = now() WHERE id = %s",
        Jsonb(job_ids), Jsonb(schedule_ids), pid,
    )
    return await _get_policy(ctx, str(pid))


@router.get("/policies/{policy_id}")
async def get_policy(policy_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    return await _get_policy(ctx, policy_id)


@router.put("/policies/{policy_id}")
async def update_policy(
    policy_id: str, body: PolicyIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user),
) -> dict[str, Any]:
    row = await _get_policy(ctx, policy_id)
    _may_change(ctx, row, user)
    data = _validated(body, ctx, user)
    if data["table_fqn"] != row["table_fqn"]:
        raise HTTPException(422, "table_fqn cannot change; delete the policy and create a new one")
    try:
        job_ids, schedule_ids = await P.apply(ctx, data, row.get("owner") or str(user))
    except Exception as e:
        _raise(e)
        raise  # pragma: no cover
    await ctx.db.execute(
        "UPDATE iceberg_maintenance_policies SET optimize_cron = %s, expire_cron = %s, orphan_cron = %s, "
        "retention_days = %s, enabled = %s, job_ids = %s, schedule_ids = %s, updated_at = now() WHERE id = %s",
        data["optimize_cron"], data["expire_cron"], data["orphan_cron"], data["retention_days"], data["enabled"],
        Jsonb(job_ids), Jsonb(schedule_ids), row["id"],
    )
    return await _get_policy(ctx, str(row["id"]))


@router.delete("/policies/{policy_id}", status_code=204)
async def delete_policy(
    policy_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user),
) -> Response:
    row = await _get_policy(ctx, policy_id)
    _may_change(ctx, row, user)
    await P.pause_all(ctx, row)
    await P.disable_jobs(ctx, row)
    await ctx.db.execute("DELETE FROM iceberg_maintenance_policies WHERE id = %s", row["id"])
    return Response(status_code=204)


@router.get("/results")
async def list_results(
    table: str | None = None,
    policy_id: str | None = None,
    action: str | None = None,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    where: list[str] = []
    args: list[Any] = []
    if table:
        try:
            where.append("p.table_fqn = %s")
            args.append(P.canonical_table(table))
        except ValueError as e:
            _raise(e)
    if policy_id:
        where.append("r.policy_id = %s")
        args.append(_uuid(policy_id))
    if action:
        where.append("r.action = %s")
        args.append(action)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    base = (
        "FROM iceberg_maintenance_results r JOIN iceberg_maintenance_policies p ON p.id = r.policy_id" + clause
    )
    total = await ctx.db.fetchval("SELECT count(*) " + base, *args)
    rows = await ctx.db.fetch(
        "SELECT r.id, r.policy_id, p.table_fqn, r.action, r.run_id, r.result, r.ts " + base
        + " ORDER BY r.ts DESC, r.id DESC LIMIT %s OFFSET %s",
        *args, limit, offset,
    )
    return {"items": rows, "total": int(total or 0)}
