from __future__ import annotations

from typing import Any

import pytest

from console_api.features.quality_checks import engine
from console_api.testing.db import make_ctx
from console_api.testing.trino import FakeTrino


class FakeIncidents:
    def __init__(self) -> None:
        self.opened: list[dict[str, Any]] = []
        self.resolved: list[dict[str, Any]] = []

    async def open(self, **kw: Any) -> dict[str, Any]:
        self.opened.append(kw)
        return kw

    async def resolve(self, **kw: Any) -> list[Any]:
        self.resolved.append(kw)
        return []


class FakeSchedules:
    def __init__(self) -> None:
        self.upserts: list[tuple[Any, ...]] = []
        self.paused: list[Any] = []
        self.deleted: list[Any] = []

    async def upsert_for_target(self, target_type: str, target_id: Any, cron: str, **opts: Any) -> dict[str, Any]:
        if cron == "bad":
            raise ValueError("bad cron")
        self.upserts.append((target_type, str(target_id), cron, opts))
        return {"id": "s1", "name": f"check:{target_id}", "cron": cron, "enabled": True, "timezone": "UTC"}

    async def list_for_target(self, target_type: str, target_id: Any) -> list[dict[str, Any]]:
        return [{"id": "s1", "name": "n", "cron": u[2], "enabled": True, "timezone": "UTC"}
                for u in self.upserts if u[1] == str(target_id)]

    async def pause_for_target(self, target_type: str, target_id: Any, name: str | None = None) -> int:
        self.paused.append(target_id)
        return 1

    async def delete_for_target(self, target_type: str, target_id: Any) -> int:
        self.deleted.append(target_id)
        return 1


@pytest.fixture(autouse=True)
def _reset() -> None:
    engine._tasks.clear()


@pytest.fixture
def trino() -> FakeTrino:
    return FakeTrino()


@pytest.fixture
def ctx(pg_db: Any, trino: FakeTrino) -> Any:
    c = make_ctx(db=pg_db, trino=trino, admins="admin")
    c.registry.register("service", "incidents", FakeIncidents())
    c.registry.register("service", "schedules", FakeSchedules())
    return c
