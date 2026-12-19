"""
Prometheus metric definitions for starkey.
All metrics are defined here and imported by the modules that increment them.
"""

from prometheus_client import Counter, Gauge, Histogram

# ── Query metrics ─────────────────────────────────────────────────────────────

QUERIES_TOTAL = Counter(
    "starkey_queries_total",
    "Total queries executed",
    ["engine", "status", "tenant"],
)

QUERY_DURATION = Histogram(
    "starkey_query_duration_seconds",
    "Query execution duration in seconds",
    ["engine", "tenant"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300),
)

ROWS_SCANNED_TOTAL = Counter(
    "starkey_rows_scanned_total",
    "Total rows scanned across all queries",
    ["engine", "tenant"],
)

BYTES_SCANNED_TOTAL = Counter(
    "starkey_bytes_scanned_total",
    "Total bytes scanned across all queries",
    ["engine", "tenant"],
)

QUERY_CACHE_HITS = Counter(
    "starkey_query_cache_hits_total",
    "Query result cache hits",
    ["tenant"],
)

QUERY_CACHE_MISSES = Counter(
    "starkey_query_cache_misses_total",
    "Query result cache misses",
    ["tenant"],
)

ROUTING_DECISIONS = Counter(
    "starkey_routing_decisions_total",
    "Query routing decisions",
    ["path", "reason"],
)

# ── Write / stream metrics ────────────────────────────────────────────────────

WRITES_TOTAL = Counter(
    "starkey_writes_total",
    "Total write operations",
    ["format", "mode", "tenant"],
)

BYTES_WRITTEN_TOTAL = Counter(
    "starkey_bytes_written_total",
    "Total bytes written",
    ["format", "tenant"],
)

ROWS_WRITTEN_TOTAL = Counter(
    "starkey_rows_written_total",
    "Total rows written",
    ["format", "tenant"],
)

STREAM_BATCHES_TOTAL = Counter(
    "starkey_stream_batches_total",
    "Total stream batches received",
    ["tenant"],
)

ICEBERG_COMMITS_TOTAL = Counter(
    "starkey_iceberg_commits_total",
    "Total Iceberg snapshot commits",
    ["tenant"],
)

# ── Iceberg maintenance metrics ──────────────────────────────────────────────

ICEBERG_COMPACTION_RUNS = Counter(
    "starkey_iceberg_compaction_runs_total",
    "Compaction runs",
    ["table", "status"],
)

ICEBERG_FILES_COMPACTED = Counter(
    "starkey_iceberg_files_compacted_total",
    "Files compacted",
    ["table"],
)

ICEBERG_SNAPSHOTS_EXPIRED = Counter(
    "starkey_iceberg_snapshots_expired_total",
    "Snapshots expired",
    ["table"],
)

ICEBERG_ORPHANS_DELETED = Counter(
    "starkey_iceberg_orphans_deleted_total",
    "Orphan files deleted",
    ["table"],
)

ICEBERG_SMALL_FILES = Gauge(
    "starkey_iceberg_small_files_gauge",
    "Current count of small files per table",
    ["table"],
)

ICEBERG_AVG_FILE_SIZE_MB = Gauge(
    "starkey_iceberg_avg_file_size_mb_gauge",
    "Average data file size in MB per table",
    ["table"],
)

# ── Connection health ─────────────────────────────────────────────────────────

CONNECTION_STATUS = Gauge(
    "starkey_connection_status",
    "Connection health (1=healthy, 0=degraded)",
    ["source"],
)

CONNECTION_RECONNECTS = Counter(
    "starkey_connection_reconnects_total",
    "Total reconnection attempts",
    ["source"],
)

DUCKDB_MEMORY_BYTES = Gauge(
    "starkey_duckdb_memory_bytes_gauge",
    "DuckDB current memory usage in bytes",
)

JWT_EXPIRY_SECONDS = Gauge(
    "starkey_jwt_expiry_seconds_gauge",
    "Seconds until JWT token expires",
)

# ── Governance ────────────────────────────────────────────────────────────────

CROSS_TEAM_QUERIES = Counter(
    "starkey_cross_team_queries_total",
    "Cross-team queries",
    ["tenant", "target_catalog"],
)

GOVERNANCE_BLOCKS = Counter(
    "starkey_governance_blocks_total",
    "Blocked unauthorized access attempts",
    ["reason"],
)

SCHEMA_EVOLUTIONS = Counter(
    "starkey_schema_evolutions_total",
    "Schema evolution events",
    ["table"],
)
