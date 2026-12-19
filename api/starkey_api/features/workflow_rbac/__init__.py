"""workflow_rbac: team-based permissions for workflows (roles from teams, schema write grants, write guard).

Registers service 'workflow_rbac', authz 'workflow_rbac' and bundle provider 'workflow_rbac' (order 16).
"""

from __future__ import annotations

from pathlib import Path

from ...core.feature import Feature
from .bundle import WorkflowRbacBundleProvider
from .router import router
from .service import WorkflowRbacService


async def startup(ctx) -> None:
    svc = WorkflowRbacService(ctx)
    ctx.registry.register("service", "workflow_rbac", svc)
    ctx.registry.register("authz", "workflow_rbac", svc.check)
    ctx.registry.register("bundle_provider", "workflow_rbac", WorkflowRbacBundleProvider())


FEATURE = Feature(
    id="workflow_rbac",
    title="Workflow permissions",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    on_startup=startup,
    optional=["teams", "jobs", "environments"],
)
