from __future__ import annotations

import asyncio
from typing import Any

import pytest

from starkey_api.features.jobs import engine
from starkey_api.testing.db import make_ctx
from starkey_api.testing.trino import FakeTrino


@pytest.fixture(autouse=True)
def _fast_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, "EVENTS_WAIT_S", 0.0)
    monkeypatch.setattr(engine, "PAGE_WAIT_S", 0.05)
    engine._ACTIVE.clear()


@pytest.fixture
def trino() -> FakeTrino:
    return FakeTrino()


@pytest.fixture
def ctx(pg_db: Any, trino: FakeTrino) -> Any:
    return make_ctx(db=pg_db, trino=trino, admins="admin")


async def drain(ctx: Any) -> None:
    """Claim and fully execute every queued run."""
    tasks: set[asyncio.Task[Any]] = set()
    await engine.tick(ctx, tasks)
    if tasks:
        await asyncio.gather(*list(tasks))


def sql_job(name: str = "j1", *sqls: str, **kw: Any) -> dict[str, Any]:
    return {
        "name": name,
        "statements": [{"kind": "sql", "sql": s} for s in (sqls or ("SELECT 1",))],
        "catalog": "iceberg", "schema_name": "scratch_jobs", "retry_backoff_s": 0, **kw,
    }
