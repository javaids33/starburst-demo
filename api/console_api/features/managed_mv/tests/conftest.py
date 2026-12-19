from __future__ import annotations

import asyncio
from typing import Any

import pytest

from console_api.features.jobs import engine
from console_api.features.jobs.registry_api import JobsService
from console_api.features.managed_mv import service
from console_api.features.managed_mv.service import ManagedMvService, refresh_action, schedule_target
from console_api.testing.db import make_ctx
from console_api.testing.trino import FakeTrino


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, "EVENTS_WAIT_S", 0.0)
    monkeypatch.setattr(engine, "PAGE_WAIT_S", 0.05)
    monkeypatch.setattr(service, "SNAPSHOT_POLL_S", 0.0)
    engine._ACTIVE.clear()


class Recorder:
    """Stand-in for the freshness / incidents services."""

    def __init__(self) -> None:
        self.kinds: list[tuple[str, str]] = []
        self.stamped: list[str] = []
        self.opened: list[dict[str, Any]] = []
        self.resolved: list[str] = []

    async def set_kind(self, fqn: str, kind: str) -> None:
        self.kinds.append((fqn, kind))

    async def upsert_event(self, fqn: str, at: Any, user: str | None, query_id: str | None) -> bool:
        self.stamped.append(fqn)
        return True

    async def open(self, kind: str, title: str, severity: str = "warning", **kw: Any) -> dict[str, Any]:
        self.opened.append({"kind": kind, "severity": severity, **kw})
        return {}

    async def resolve(self, dedup_key: str | None = None, **kw: Any) -> list[Any]:
        self.resolved.append(str(dedup_key))
        return []


@pytest.fixture
def trino() -> FakeTrino:
    t = FakeTrino()
    t.when(r"^EXPLAIN", rows=[['{"inputTableColumnInfos":[{"table":{"catalog":"iceberg","schemaTable":'
                               '{"schema":"tpch_raw","table":"nation"}}}]}']])
    t.when(r"^CREATE TABLE .* AS", rows=[[25]], update_type="CREATE TABLE")
    t.when(r"\$snapshots", rows=[[111]])
    t.when(r"^SHOW TABLES", rows=[["m1__v1"]])
    t.when(r"table_comments", rows=[])
    return t


@pytest.fixture
def rec() -> Recorder:
    return Recorder()


@pytest.fixture
def ctx(pg_db: Any, trino: FakeTrino, rec: Recorder) -> Any:
    c = make_ctx(db=pg_db, trino=trino, admins="admin")
    c.registry.register("service", "jobs", JobsService(c))
    c.registry.register("service", "managed_mv", ManagedMvService(c))
    c.registry.register("service", "freshness", rec)
    c.registry.register("service", "incidents", rec)
    c.registry.register("job_action", "managed_mv.refresh", refresh_action)
    c.registry.register("schedule_target", "mv", schedule_target)
    return c


@pytest.fixture
def drain() -> Any:
    async def _drain(ctx: Any) -> None:
        tasks: set[asyncio.Task[Any]] = set()
        await engine.tick(ctx, tasks)
        if tasks:
            await asyncio.gather(*list(tasks))

    return _drain
