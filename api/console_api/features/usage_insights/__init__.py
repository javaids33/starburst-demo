from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .worker import run

# teams and workflow_rbac are soft: without them a non-admin only sees insights for tables they have read themselves.
FEATURE = Feature(
    id="usage_insights",
    title="Usage insights",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    optional=["teams", "workflow_rbac"],
)
