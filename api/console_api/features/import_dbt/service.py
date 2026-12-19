# ruff: noqa: E501
"""Apply a plan: create managed MVs, jobs and the DAG, record the batch. Best-effort rollback on failure."""

from __future__ import annotations

import inspect
import logging
import uuid
from typing import Any

from ...core.db import Jsonb
from .plan import Plan

log = logging.getLogger("console.import_dbt")


class Conflict(Exception):
    """Something the import would create already exists (HTTP 409)."""


class PolicyError(ValueError):
    """The team may not write where the import would write (HTTP 422)."""


class Unavailable(Exception):
    """A required service is missing (HTTP 503)."""


def _modules() -> tuple[Any, Any, Any]:
    """Lazy imports of the owners' service modules (the registry services do not expose create/delete)."""
    from ..dags import service as dags_service
    from ..jobs import service as jobs_service
    from ..managed_mv import service as mv_service

    return jobs_service, dags_service, mv_service


async def conflicts(ctx: Any, plan: Plan) -> list[str]:
    jobs_service, dags_service, _ = _modules()
    out: list[str] = []
    for j in plan.jobs:
        if await jobs_service.get_job(ctx.db, j["name"]) is not None:
            out.append(f"job {j['name']}")
    for m in plan.mvs:
        if await ctx.db.fetchval(
            "SELECT 1 FROM managed_mv_defs WHERE catalog = %s AND schema_name = %s AND name = %s",
            m["catalog"], m["schema_name"], m["name"],
        ):
            out.append(f"managed MV {m['catalog']}.{m['schema_name']}.{m['name']}")
    if await dags_service.get_dag(ctx.db, plan.dag_name) is not None:
        out.append(f"DAG {plan.dag_name}")
    return out


async def check_writes_policy(ctx: Any, user: str, options: dict[str, Any], plan: Plan) -> None:
    """Same guard as POST /jobs and import_airflow: the team's workflow_rbac write grants."""
    rbac = ctx.registry.service("workflow_rbac")
    authz = ctx.registry.get("authz", "workflow_rbac")

    async def _w(v: Any) -> Any:
        return await v if inspect.isawaitable(v) else v

    items: list[tuple[Any, list[Any]]] = []
    for j in plan.jobs:
        items.append((j.get("team") or options.get("team"), list(j.get("statements") or [])))
    for m in plan.mvs:
        stmt = f'CREATE TABLE "{m["catalog"]}"."{m["schema_name"]}"."{m["name"]}" AS SELECT 1'
        items.append((m.get("team") or options.get("team"), [{"kind": "sql", "sql": stmt}]))
    checked: set[Any] = set()
    for team, stmts in items:
        if not team:
            continue
        if authz is not None and team not in checked:
            if not await _w(authz(user, "edit", {"type": "job", "team": team})):
                raise PolicyError(f"not allowed to edit jobs of team {team!r}")
        checked.add(team)
        if rbac is None:
            continue
        try:
            res = await _w(rbac.check_writes(team, stmts))
        except ValueError as e:
            raise PolicyError(str(e)) from e
        if res:
            raise PolicyError(f"writes outside the team's grants: {res}")


async def apply(ctx: Any, plan: Plan, user: str, options: dict[str, Any]) -> dict[str, Any]:
    if ctx.registry.service("jobs") is None or ctx.registry.service("managed_mv") is None:
        raise Unavailable("the jobs and managed_mv services are required")
    jobs_service, dags_service, mv_service = _modules()
    clash = await conflicts(ctx, plan)
    if clash:
        raise Conflict("already exists: " + "; ".join(clash))
    await check_writes_policy(ctx, user, options, plan)
    batch = uuid.uuid4()
    created: dict[str, list[Any]] = {"mvs": [], "jobs": [], "dag": []}
    try:
        for m in plan.mvs:
            d = await mv_service.create_mv(ctx, dict(m), created_by=user)
            created["mvs"].append({"id": d["id"], "fqn": d["fqn"], "job_id": d.get("job_id")})
        for j in plan.jobs:
            jid = await jobs_service.create_job(ctx, dict(j), created_by=user)
            created["jobs"].append({"id": jid, "name": j["name"]})
        nodes = [{"key": n["key"], "job_name": n["job_name"]} for n in plan.dag_nodes]
        dag_id = await dags_service.create_dag(
            ctx,
            {"name": plan.dag_name, "nodes": nodes, "edges": plan.dag_edges, "owner": user,
             "team": options.get("team"),
             "description": f"Imported from dbt project {plan.project}"},
            created_by=user,
        )
        created["dag"].append({"id": dag_id, "name": plan.dag_name})
    except Exception as e:
        await _rollback(ctx, created)
        await ctx.db.execute(
            "INSERT INTO import_dbt_batches (id, project, dag_name, schema_version, state, created_by, summary, options, error) "
            "VALUES (%s, %s, %s, %s, 'failed', %s, %s, %s, %s)",
            batch, plan.project, plan.dag_name, plan.schema_version, user, Jsonb(plan.summary()),
            Jsonb(_safe_opts(options)), str(e)[:1000],
        )
        raise
    await ctx.db.execute(
        "INSERT INTO import_dbt_batches (id, project, dag_id, dag_name, schema_version, state, created_by, summary, "
        "created, options) VALUES (%s, %s, %s, %s, %s, 'applied', %s, %s, %s, %s)",
        batch, plan.project, uuid.UUID(dag_id), plan.dag_name, plan.schema_version, user, Jsonb(plan.summary()),
        Jsonb(created), Jsonb(_safe_opts(options)),
    )
    return {"batch_id": str(batch), "project": plan.project, "dag_id": dag_id, "dag_name": plan.dag_name,
            "created": created, "summary": plan.summary(), "warnings": plan.warnings}


def _safe_opts(options: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in options.items() if k in ("overrides", "default_catalog", "dag_name", "team", "project", "include_tests")}


async def _rollback(ctx: Any, created: dict[str, list[Any]]) -> None:
    jobs_service, _, mv_service = _modules()
    for j in reversed(created["jobs"]):
        try:
            await jobs_service.delete_job(ctx, j["id"])
        except Exception:
            log.warning("rollback: deleting job %s failed", j["name"], exc_info=True)
    for m in reversed(created["mvs"]):
        try:
            await mv_service.delete_mv(ctx, m["id"], drop_objects=False)
        except Exception:
            log.warning("rollback: deleting MV %s failed", m["fqn"], exc_info=True)


async def list_batches(ctx: Any, limit: int = 100) -> list[dict[str, Any]]:
    rows = await ctx.db.fetch(
        "SELECT id, project, dag_id, dag_name, schema_version, state, created_by, created_at, summary, error "
        "FROM import_dbt_batches ORDER BY created_at DESC LIMIT %s", limit,
    )
    return [{**r, "id": str(r["id"]), "dag_id": str(r["dag_id"]) if r.get("dag_id") else None} for r in rows]


async def get_batch(ctx: Any, batch_id: str) -> dict[str, Any] | None:
    try:
        bid = uuid.UUID(batch_id)
    except ValueError:
        return None
    r = await ctx.db.fetchrow("SELECT * FROM import_dbt_batches WHERE id = %s", bid)
    if r is None:
        return None
    return {**r, "id": str(r["id"]), "dag_id": str(r["dag_id"]) if r.get("dag_id") else None}
