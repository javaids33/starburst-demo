"""pod_audit_ingest: embedded data pods ship query audit records here (POST /batch, Bearer pod token).

GET /summary?pod_id=... returns per-pod usage: qps, p50/p95 duration, engine split, error rate and top tables.
A retention worker deletes records older than 30 days.
"""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router
from .service import retention_worker

FEATURE = Feature(
    id="pod_audit_ingest",
    title="Data pod audit",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[retention_worker],
    requires=["pod_registry"],
)
