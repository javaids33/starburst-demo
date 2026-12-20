# ruff: noqa: E501
"""Every metric: tab, title, one-line definition and data source. The UI renders these next to each chart."""

from __future__ import annotations

from typing import Any

ROLLUP = "query_events, hourly rollup (platform_metrics_hourly)"
SAMPLES = "cluster_overview samples, hourly rollup (platform_metrics_capacity)"

METRICS: dict[str, dict[str, Any]] = {
    # ---- query plane
    "failure_rate": {"tab": "query", "title": "Failure rate and top error codes",
        "definition": "Failed queries divided by non-cancelled queries per period, with the most frequent error codes.",
        "source": ROLLUP + " and platform_metrics_errors"},
    "queue_wait": {"tab": "query", "title": "Queue wait p50 / p95 / p99",
        "definition": "Percentiles of the time a query waited before it started, from a log-bucket histogram (accurate to a bucket).",
        "source": "query_events.queued_s, platform_metrics_hist"},
    "plan_vs_exec": {"tab": "query", "title": "Planning versus execution time",
        "definition": "Mean seconds per query spent queued, analysing and planning, and executing.",
        "source": "query_events.queued_s / analysis_s / planning_s / execution_s, " + ROLLUP},
    "cost_by_dim": {"tab": "query", "title": "CPU and scan cost by user, team or group",
        "definition": "CPU seconds and bytes scanned, summed per user, per team (teams feature rules) or per Trino group.",
        "source": "query_events.cpu_s / physical_input_bytes / groups, " + ROLLUP},
    "scan_efficiency": {"tab": "query", "title": "Scan efficiency",
        "definition": "Bytes scanned per row returned: a high ratio means filters or partitioning are not pruning.",
        "source": "query_events.physical_input_bytes / output_rows, " + ROLLUP},
    "write_footprint": {"tab": "query", "title": "Write footprint",
        "definition": "Bytes and rows written by finished queries, by output table and by team.",
        "source": "query_events.written_bytes / written_rows / output_table (platform_metrics_tables)"},
    "table_heat": {"tab": "query", "title": "Table heat and dead tables",
        "definition": "Tables rated hot to dormant by recent reads, and the biggest dormant tables.",
        "source": "dataset_heat service (dataset_heat_daily rollup)"},
    "view_usage": {"tab": "query", "title": "View dependency usage",
        "definition": "How often each view is read and which base tables sit behind it.",
        "source": "lineage_edges (view edges) and platform_metrics_tables reads"},
    "repeated_queries": {"tab": "query", "title": "Repeated queries: cache and MV candidates",
        "definition": "Same-fingerprint queries run many times, ranked by the CPU a cache or materialized view would save.",
        "source": "query_events.fingerprint (platform_metrics_fingerprints)"},
    "client_adoption": {"tab": "query", "title": "Client and driver adoption",
        "definition": "Queries and users per client tool (from source) and per driver and version (from user agent).",
        "source": "query_events.source / user_agent, " + ROLLUP},
    "memory_pressure": {"tab": "query", "title": "Memory pressure and spill",
        "definition": "Peak query memory against the cluster's heap, and queries that spilled to disk.",
        "source": "query_events.peak_total_memory_bytes / spilled_bytes; heap from " + SAMPLES},
    # ---- capacity plane
    "cpu_utilisation": {"tab": "capacity", "title": "CPU utilisation",
        "definition": "Process CPU load of the Trino coordinator JVM (processCpuLoad from /v1/status), mean and peak per hour.",
        "source": SAMPLES},
    "node_churn": {"tab": "capacity", "title": "Node churn",
        "definition": "Active workers per hour from system.runtime.nodes, and workers joining or leaving between samples.",
        "source": SAMPLES},
    "heap_headroom": {"tab": "capacity", "title": "Heap and query-memory headroom",
        "definition": "Peak JVM heap used as a share of heap available, and the largest single-query peak memory.",
        "source": SAMPLES + "; query_events.peak_total_memory_bytes"},
    "autoscale_lag": {"tab": "capacity", "title": "Autoscale lag",
        "definition": "Periods where queries queued while the node count stayed flat, and how long scale-up took to react.",
        "source": SAMPLES},
    "rg_saturation": {"tab": "capacity", "title": "Resource-group saturation",
        "definition": "Peak running and queued queries per resource group against its hard concurrency and queue limits.",
        "source": "system.runtime.queries samples (platform_metrics_rg) and trino_rg.resource_groups"},
    "concurrency_heatmap": {"tab": "capacity", "title": "Concurrency heat map",
        "definition": "Mean running queries by day of week and hour of day.",
        "source": SAMPLES},
    # ---- governance and platform
    "access_denied": {"tab": "governance", "title": "Access-denied rate",
        "definition": "Queries that failed with PERMISSION_DENIED or Access Denied, plus the console's own refusals: API 403 and 401 responses and writes outside a team's grants (422).",
        "source": ROLLUP + "; core_access_events written by the request middleware (platform_metrics_api); test users excluded"},
    "grant_churn": {"tab": "governance", "title": "Grant and role churn",
        "definition": "Changes to workflow_rbac grants, team members and team mappings, found by snapshot diff.",
        "source": "workflow_rbac_grants, teams_members, teams_mappings (platform_metrics_audit)"},
    "worksheet_usage": {"tab": "governance", "title": "Worksheet usage",
        "definition": "Saved and shared queries per owner, and query-editor runs per user and team.",
        "source": "query_editor_saved; query_events with source console-editor"},
    "job_reliability": {"tab": "governance", "title": "Job and DAG reliability",
        "definition": "Share of finished job and DAG runs that succeeded, retries, and mean time from a failure to the next success.",
        "source": "jobs_runs, dags_runs"},
    "platform_jobs": {"tab": "governance", "title": "Discovery and retention volume",
        "definition": "Console-internal queries per feature (crawls, samplers), Iceberg maintenance runs, and event retention.",
        "source": "query_events (internal), iceberg_maintenance_results, gov_inventory_objects"},
    # ---- cross plane
    "cost_by_rg_hour": {"tab": "cross", "title": "Cost per resource group by hour",
        "definition": "Allocated query cost (cost_model rates) summed per resource group and hour.",
        "source": "cost_model_query (platform_metrics_cost)"},
    "denied_retries": {"tab": "cross", "title": "Denied, then retried",
        "definition": "Denied queries and denied API requests followed within N minutes by the same user repeating the same table, fingerprint or endpoint, and whether it then succeeded.",
        "source": "platform_metrics_denials joined to query_events; core_access_events (denied API requests and the successful writes that follow them)"},
    "queue_vs_load": {"tab": "cross", "title": "Queue time and failures against cluster load",
        "definition": "Hourly p95 queue wait and failed queries on the same time axis as cluster CPU and running queries.",
        "source": ROLLUP + " and " + SAMPLES},
}

TABS = [
    {"id": "query", "label": "Query plane"},
    {"id": "capacity", "label": "Capacity plane"},
    {"id": "governance", "label": "Governance and platform"},
    {"id": "cross", "label": "Cross-plane"},
]


def info(metric_id: str) -> dict[str, Any]:
    m = METRICS[metric_id]
    return {"id": metric_id, "title": m["title"], "definition": m["definition"], "source": m["source"]}


def for_tab(tab: str) -> list[str]:
    return [k for k, v in METRICS.items() if v["tab"] == tab]
