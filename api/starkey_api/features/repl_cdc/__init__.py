"""repl_cdc: log-based CDC replication (Debezium topic -> Iceberg MERGE, offsets stored after the commit).

See engine.py for the batch algorithm and the exactly-once reasoning. Off by default in practice: with no jobs the
worker only lists jobs; the Kafka side comes from the optional `cdc` compose profile (repl_cdc_infra).
"""

from __future__ import annotations

from pathlib import Path

from ...core.feature import Feature
from .router import router
from .worker import run

FEATURE = Feature(
    id="repl_cdc",
    title="CDC replication",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    optional=["catalogs_admin", "repl_jobs"],
)
