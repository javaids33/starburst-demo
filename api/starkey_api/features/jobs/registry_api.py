"""Registry registrations: service 'jobs', schedule_target 'job'."""

from __future__ import annotations

from typing import Any

from . import engine, service


class JobsService:
    """Registered as service 'jobs' (resolve lazily from other features)."""

    def __init__(self, ctx: Any):
        self.ctx = ctx

    async def create_job(self, spec: dict[str, Any]) -> str:
        return await service.create_job(self.ctx, spec)

    async def update_job(self, job_id: Any, spec: dict[str, Any]) -> dict[str, Any]:
        return await service.update_job(self.ctx, job_id, spec, created_by=spec.get("created_by"), allow_generated=True)

    async def enqueue_run(
        self, job_id: Any, trigger: str = "api", params: dict[str, Any] | None = None, run_as: str | None = None,
        extra_tags: Any = (),
    ) -> str:
        return await service.enqueue_run(self.ctx, job_id, trigger, params, run_as, extra_tags)

    async def get_run(self, run_id: Any) -> dict[str, Any] | None:
        return await service.get_run(self.ctx, run_id)

    async def get_job(self, job_id: Any) -> dict[str, Any] | None:
        return await service.get_job(self.ctx.db, job_id)

    async def cancel_run(self, run_id: Any) -> str | None:
        return await engine.cancel_run(self.ctx, run_id)


async def schedule_target(ctx: Any, target_id: Any, params: dict[str, Any] | None, trigger: str) -> str:
    """schedules -> jobs: queue a run (exactly one run.finished follows, even for a disabled job)."""
    job = await service.get_job(ctx.db, target_id)
    if job is None:
        raise service.NotFound(str(target_id))
    trig = trigger if trigger in service.TRIGGERS else "cron"
    run_id = await service.enqueue_run(ctx, job["id"], trig, params or {}, job.get("owner"))
    if not job["enabled"]:
        await engine.terminate(ctx, run_id, "cancelled", "job is disabled")
    return run_id
