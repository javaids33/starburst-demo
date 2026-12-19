"""Registry registrations: service 'dags', schedule_target 'dag'."""

from __future__ import annotations

from typing import Any

from . import service


class DagsService:
    """Registered as service 'dags' (resolve lazily from other features)."""

    def __init__(self, ctx: Any):
        self.ctx = ctx

    async def create_or_replace_generated(
        self, name: str, nodes: list[dict[str, Any]], edges: list[dict[str, Any]], generated_by: str
    ) -> str:
        return await service.create_or_replace_generated(self.ctx, name, nodes, edges, generated_by)

    async def run(
        self, dag_id: Any, trigger: str = "api", params: dict[str, Any] | None = None,
        only_nodes: list[str] | None = None, run_as: str | None = None,
    ) -> str:
        return await service.start_run(self.ctx, dag_id, trigger, params, run_as, only_nodes)

    async def plan(self, dag_id: Any, only_nodes: list[str] | None = None) -> dict[str, Any]:
        return await service.plan(self.ctx, dag_id, only_nodes)


async def schedule_target(ctx: Any, target_id: Any, params: dict[str, Any] | None, trigger: str) -> str:
    """schedules -> dags: start a run (exactly one run.finished follows)."""
    dag = await service.get_dag(ctx.db, target_id)
    if dag is None:
        raise service.NotFound(str(target_id))
    return await service.start_run(ctx, dag["id"], trigger or "cron", params or {}, dag.get("owner"))
