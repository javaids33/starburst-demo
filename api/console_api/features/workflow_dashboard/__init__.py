"""workflow_dashboard: orchestration overview (runs, failures, held DAGs, cost per workflow).

Reads jobs/dags views and query_events only; no tables of its own.
"""

from console_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="workflow_dashboard",
    title="Workflow overview",
    router=router,
    requires=["jobs", "dags"],
    optional=["schedules", "cost_model"],
)
