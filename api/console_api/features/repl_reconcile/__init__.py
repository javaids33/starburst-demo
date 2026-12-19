"""repl_reconcile: counts / key-hash reconciliation of replicated tables and hard-delete detection."""

from __future__ import annotations

from pathlib import Path

from ...core.feature import Feature
from .router import router
from .worker import run

FEATURE = Feature(
    id="repl_reconcile",
    title="Replication reconcile",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    requires=["repl_jobs"],
)
