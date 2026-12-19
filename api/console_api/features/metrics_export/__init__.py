"""Prometheus exporter: GET /api/v1/metrics_export/prometheus (text exposition format).

Trino's own /metrics is 401 and /v1/metrics is 404 on 484, so Trino Console exports the numbers it already samples
(cluster_overview) and reads (query_events, incidents). No migrations and no workers: every scrape is a read.
"""

from console_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="metrics_export",
    title="Metrics export (Prometheus)",
    router=router,
    # Soft ordering only: the exporter degrades (omits the families it cannot read) when these are absent.
    optional=["cluster_overview", "incidents"],
)
