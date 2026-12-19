from __future__ import annotations

import asyncio
from typing import Any

import pytest

from starkey_api.features.repl_jobs import engine
from starkey_api.testing.db import make_ctx
from starkey_api.testing.trino import FakeTrino


class SlowTrino(FakeTrino):
    """FakeTrino that records the peak number of concurrent MERGE/INSERT statements."""

    def __init__(self) -> None:
        super().__init__()
        self.active = 0
        self.peak = 0

    async def execute(self, sql: str, **kw: Any) -> Any:
        slow = sql.startswith("MERGE") or sql.startswith("INSERT")
        if slow:
            self.active += 1
            self.peak = max(self.peak, self.active)
            await asyncio.sleep(0.15)
        try:
            return await super().execute(sql, **kw)
        finally:
            if slow:
                self.active -= 1


class FakeDrift:
    def __init__(self, status: str = "ok") -> None:
        self.status = status
        self.calls: list[Any] = []

    async def check(self, job_id: Any) -> dict[str, Any]:
        self.calls.append(job_id)
        return {"status": self.status, "changes": []}


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, "EVENTS_WAIT_S", 0.0)
    monkeypatch.setattr(engine, "LOCK_POLL_S", 0.02)
    engine._tasks.clear()


def script_source(t: FakeTrino, *, max_cursor: str | None = "2026-01-02 00:00:00.000000 UTC", count: int = 3,
                  merged: int = 3) -> FakeTrino:
    t.when(r"information_schema\.columns", ["column_name", "data_type"],
           [["order_id", "integer"], ["status", "varchar"], ["updated_at", "timestamp(6) with time zone"]])
    t.when(r"information_schema\.tables", ["x"], [[1]])
    t.when(r"SELECT CAST\(max", ["m"], [[max_cursor]] if max_cursor else [])
    t.when(r"SELECT count\(\*\)", ["c"], [[count]])
    t.when(r"^MERGE", ["rows"], [[merged]], update_type="MERGE")
    return t


@pytest.fixture
def trino() -> SlowTrino:
    return SlowTrino()


@pytest.fixture
def ctx(pg_db: Any, trino: SlowTrino) -> Any:
    return make_ctx(db=pg_db, trino=trino, admins="admin")


JOB = {
    "name": "orders_repl", "source_catalog": "src_pg", "src_schema": "public", "src_table": "orders",
    "target_schema": "scratch_repl_jobs", "target_table": "orders", "mode": "incremental",
    "pk_columns": ["order_id"], "cursor_column": "updated_at",
}
