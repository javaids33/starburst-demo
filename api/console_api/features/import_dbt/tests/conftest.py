from __future__ import annotations

from typing import Any

import pytest

from console_api.features.jobs import engine
from console_api.features.jobs.registry_api import JobsService
from console_api.features.managed_mv import service as mv_service
from console_api.features.managed_mv.service import ManagedMvService, refresh_action, schedule_target
from console_api.testing.db import make_ctx
from console_api.testing.trino import FakeTrino


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, "EVENTS_WAIT_S", 0.0)
    monkeypatch.setattr(mv_service, "SNAPSHOT_POLL_S", 0.0)
    engine._ACTIVE.clear()


@pytest.fixture
def trino() -> FakeTrino:
    t = FakeTrino()
    t.when(r"^EXPLAIN", rows=[['{"inputTableColumnInfos":[]}']])
    return t


@pytest.fixture
def ctx(pg_db: Any, trino: FakeTrino) -> Any:
    c = make_ctx(db=pg_db, trino=trino, admins="admin")
    c.registry.register("service", "jobs", JobsService(c))
    c.registry.register("service", "managed_mv", ManagedMvService(c))
    c.registry.register("job_action", "managed_mv.refresh", refresh_action)
    c.registry.register("schedule_target", "mv", schedule_target)
    return c
