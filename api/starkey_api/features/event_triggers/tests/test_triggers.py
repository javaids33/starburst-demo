from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from starkey_api.features.event_triggers import FEATURE, service
from starkey_api.testing import FakeTrino
from starkey_api.testing.db import make_ctx

pytestmark = pytest.mark.pg_features("event_triggers")

FQN = "iceberg.demo.orders"
T0 = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)


class Events:
    """Scripted watermark: every call drains the queued rows once (like a clean batch exit)."""

    def __init__(self) -> None:
        self.queue: list[dict[str, Any]] = []

    def add(self, tags: list[str] | None = None, table: str = FQN, state: str = "FINISHED") -> None:
        self.queue.append({"output_table": table, "client_tags": tags or [], "state": state})

    def patch(self, monkeypatch: pytest.MonkeyPatch) -> None:
        events = self

        @asynccontextmanager
        async def batch(ctx: Any, consumer: str, limit: int = 500, **kw: Any) -> Any:
            rows, events.queue = list(events.queue), []
            yield rows

        monkeypatch.setattr(service.watermark, "batch", batch)


class Snap:
    """Mutable snapshot answer for FakeTrino."""

    def __init__(self, trino: FakeTrino) -> None:
        self.sid = 100
        self.at = T0 - timedelta(hours=1)
        trino.when(r"\$snapshots", columns=["snapshot_id", "committed_at"], rows=[])
        self.trino = trino
        self.set(100, self.at)

    def set(self, sid: int, at: datetime) -> None:
        self.sid, self.at = sid, at
        self.trino.when(r"\$snapshots", columns=["snapshot_id", "committed_at"], rows=[[sid, at.isoformat()]])


class Calls:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], str]] = []

    async def __call__(self, ctx: Any, target_id: Any, params: Any, trigger: str) -> str:
        self.calls.append((str(target_id), dict(params), trigger))
        return f"run-{len(self.calls)}"


@pytest.fixture
def env(pg_db: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    trino = FakeTrino()
    ctx = make_ctx(db=pg_db, trino=trino, admins="admin")
    calls = Calls()
    ctx.registry.register("schedule_target", "job", calls)
    ev = Events()
    ev.patch(monkeypatch)
    return ctx, ev, Snap(trino), calls


async def _mk(ctx: Any, **kw: Any) -> dict[str, Any]:
    body = {"target_type": "job", "target_id": "j1", "watch_fqn": FQN, "debounce_s": 60, **kw}
    return await service.create(ctx, body, "alice")


async def test_five_rapid_inserts_one_run(env: Any) -> None:
    ctx, ev, snap, calls = env
    t = await _mk(ctx)
    assert t["last_snapshot_id"] == 100
    for _ in range(5):
        ev.add()
    snap.set(105, T0)
    await service.tick(ctx, False, T0)
    await service.tick(ctx, False, T0 + timedelta(seconds=30))  # inside debounce
    assert calls.calls == []
    await service.tick(ctx, False, T0 + timedelta(seconds=61))
    await service.tick(ctx, False, T0 + timedelta(seconds=300))
    assert calls.calls == [("j1", {"snapshot_id": 105}, "data")]
    row = await ctx.db.fetchrow("SELECT * FROM event_triggers_triggers WHERE id = %s", t["id"])
    assert row["pending_since"] is None and row["last_snapshot_id"] == 105 and row["last_run_id"] == "run-1"
    assert len(ctx.bus.published("event_trigger.fired")) == 1


async def test_rapid_events_slide_the_debounce_window_once(env: Any) -> None:
    ctx, ev, snap, calls = env
    await _mk(ctx)
    ev.add()
    await service.tick(ctx, False, T0)
    ev.add()
    await service.tick(ctx, False, T0 + timedelta(seconds=50))
    await service.tick(ctx, False, T0 + timedelta(seconds=100))  # 50s since last write
    assert calls.calls == []
    await service.tick(ctx, False, T0 + timedelta(seconds=111))
    assert len(calls.calls) == 1


async def test_target_write_does_not_retrigger(env: Any) -> None:
    ctx, ev, snap, calls = env
    await _mk(ctx)
    snap.set(200, T0)
    ev.add(tags=["starkey", "feature:jobs", "job:j1"])  # the target's own write
    await service.tick(ctx, True, T0 + timedelta(seconds=1))
    # later polls see the snapshot as already absorbed
    await service.tick(ctx, True, T0 + timedelta(seconds=120))
    await service.tick(ctx, True, T0 + timedelta(seconds=400))
    assert calls.calls == []
    # another job's write does fire
    ev.add(tags=["job:other"])
    await service.tick(ctx, False, T0 + timedelta(seconds=500))
    await service.tick(ctx, False, T0 + timedelta(seconds=600))
    assert len(calls.calls) == 1


async def test_failed_or_other_table_events_ignored(env: Any) -> None:
    ctx, ev, snap, calls = env
    await _mk(ctx)
    ev.add(state="FAILED")
    ev.add(table="iceberg.demo.other")
    await service.tick(ctx, False, T0)
    await service.tick(ctx, False, T0 + timedelta(seconds=500))
    assert calls.calls == []


async def test_external_snapshot_detected_by_polling(env: Any) -> None:
    ctx, ev, snap, calls = env
    await _mk(ctx)
    snap.set(300, T0 - timedelta(seconds=2))  # too fresh: wait for events to settle
    await service.tick(ctx, True, T0)
    assert (await ctx.db.fetchval("SELECT pending_since FROM event_triggers_triggers")) is None
    await service.tick(ctx, True, T0 + timedelta(seconds=30))  # now settled -> pending
    assert (await ctx.db.fetchval("SELECT pending_since FROM event_triggers_triggers")) is not None
    await service.tick(ctx, True, T0 + timedelta(seconds=100))
    assert calls.calls == [("j1", {"snapshot_id": 300}, "data")]
    await service.tick(ctx, True, T0 + timedelta(seconds=400))
    assert len(calls.calls) == 1


async def test_restart_does_not_double_trigger(env: Any) -> None:
    ctx, ev, snap, calls = env
    await _mk(ctx)
    ev.add()
    snap.set(400, T0)
    await service.tick(ctx, False, T0)
    await service.tick(ctx, False, T0 + timedelta(seconds=70))
    assert len(calls.calls) == 1
    # "restart": a fresh pass with persisted state, same snapshot, no new events
    await service.tick(ctx, True, T0 + timedelta(seconds=200))
    await service.tick(ctx, True, T0 + timedelta(seconds=500))
    assert len(calls.calls) == 1
    # a second claimant loses the race
    row = await ctx.db.fetchrow("SELECT * FROM event_triggers_triggers")
    assert await service.fire(ctx, row) is False
    assert len(calls.calls) == 1


async def test_failed_fire_retries_after_debounce(env: Any) -> None:
    ctx, ev, snap, calls = env
    ctx.registry.unregister("schedule_target", "job")
    await _mk(ctx)
    ev.add()
    await service.tick(ctx, False, T0)
    await service.tick(ctx, False, T0 + timedelta(seconds=61))
    row = await ctx.db.fetchrow("SELECT * FROM event_triggers_triggers")
    assert "not installed" in row["last_error"] and row["pending_since"] is not None
    ctx.registry.register("schedule_target", "job", calls)
    await service.tick(ctx, False, T0 + timedelta(seconds=200))
    assert len(calls.calls) == 1


async def test_disabled_trigger_does_nothing(env: Any) -> None:
    ctx, ev, snap, calls = env
    await _mk(ctx, enabled=False)
    ev.add()
    await service.tick(ctx, True, T0)
    await service.tick(ctx, True, T0 + timedelta(seconds=500))
    assert calls.calls == []


def client(ctx: Any, user: str = "alice") -> AsyncClient:
    app = FastAPI()
    app.state.ctx = ctx
    app.include_router(FEATURE.router, prefix="/api/v1/event_triggers")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t", headers={"X-Starkey-User": user})


async def test_crud_api(env: Any) -> None:
    ctx, *_ = env
    body = {"target_type": "job", "target_id": "j9", "watch_fqn": "Iceberg.Demo.Orders$snapshots", "debounce_s": 5}
    async with client(ctx) as c:
        r = await c.post("/api/v1/event_triggers/triggers", json=body)
        assert r.status_code == 201, r.text
        tid = r.json()["id"]
        assert r.json()["watch_fqn"] == FQN
        assert (await c.post("/api/v1/event_triggers/triggers", json=body)).status_code == 409
        assert (await c.post("/api/v1/event_triggers/triggers", json={**body, "watch_fqn": "a.b"})).status_code == 422
        assert (await c.post("/api/v1/event_triggers/triggers", json={**body, "target_type": "x"})).status_code == 422
        r = await c.get("/api/v1/event_triggers")
        assert r.json()["total"] == 1
        r = await c.get("/api/v1/event_triggers/triggers", params={"target_id": "j9"})
        assert r.json()["items"][0]["id"] == tid
        assert (await c.get("/api/v1/event_triggers/targets")).json()["items"] == [{"type": "job", "label": "Job"}]
        r = await c.patch(f"/api/v1/event_triggers/triggers/{tid}", json={"enabled": False, "debounce_s": 9})
        assert r.json()["enabled"] is False and r.json()["debounce_s"] == 9
    async with client(ctx, "mallory") as c:
        assert (await c.delete(f"/api/v1/event_triggers/triggers/{tid}")).status_code == 403
    async with client(ctx, "admin") as c:
        assert (await c.delete(f"/api/v1/event_triggers/triggers/{tid}")).status_code == 204
        assert (await c.get(f"/api/v1/event_triggers/triggers/{tid}")).status_code == 404
