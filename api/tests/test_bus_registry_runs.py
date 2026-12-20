"""Bus, registry, runs.finish, assert_run_finished_once."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

import pytest

from console_api.core import runs
from console_api.core.bus import EventBus
from console_api.core.registry import Registry
from console_api.testing import assert_run_finished_once, make_ctx

# ---------------------------------------------------------------- bus


async def test_publish_subscribe_fanout():
    bus = EventBus()
    s1 = bus.subscribe("catalog.changed")
    s2 = bus.subscribe("catalog.changed")
    other = bus.subscribe("tag.changed")
    bus.publish("catalog.changed", {"name": "lake", "action": "create"})
    assert await s1.get(timeout=1) == {"name": "lake", "action": "create"}
    assert await s2.get(timeout=1) == {"name": "lake", "action": "create"}
    assert other.queue.empty()


async def test_async_iteration_and_close():
    bus = EventBus()
    got = []
    async with bus.subscribe("team.changed") as sub:
        bus.publish("team.changed", {"team": "a", "action": "create"})
        bus.publish("team.changed", {"team": "b", "action": "delete"})
        async for evt in sub:
            got.append(evt["team"])
            if len(got) == 2:
                break
    assert got == ["a", "b"]
    assert bus.subscriber_count("team.changed") == 0


async def test_full_queue_drops_instead_of_blocking(caplog):
    bus = EventBus(queue_size=3)
    slow = bus.subscribe("query.completed")
    fast = bus.subscribe("query.completed", maxsize=100)
    caplog.set_level(logging.WARNING, logger="console.bus")
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    for i in range(10):
        bus.publish("query.completed", {"i": i})  # sync and non-blocking
    assert loop.time() - t0 < 0.5
    assert slow.queue.qsize() == 3 and slow.dropped == 7
    assert fast.queue.qsize() == 10 and fast.dropped == 0
    assert bus.dropped == 7
    assert any("queue full" in r.message for r in caplog.records)
    assert [(await slow.get(timeout=1))["i"] for _ in range(3)] == [0, 1, 2]


async def test_on_decorator_handlers_and_errors(caplog):
    bus = EventBus()
    seen: list[int] = []

    @bus.on("schedule.fired")
    async def handler(evt):
        if evt["n"] == 1:
            raise RuntimeError("handler boom")
        seen.append(evt["n"])

    @bus.on("schedule.fired")
    def sync_handler(evt):
        seen.append(evt["n"] * 100)

    await bus.start()
    caplog.set_level(logging.ERROR, logger="console.bus")
    for n in (1, 2):
        bus.publish("schedule.fired", {"n": n})
    for _ in range(50):
        if len(seen) >= 3:
            break
        await asyncio.sleep(0.01)
    await bus.stop()
    assert sorted(seen) == [2, 100, 200]
    assert any("handler" in r.message for r in caplog.records)


async def test_record_history():
    bus = EventBus(record=True)
    bus.publish("tag.changed", {"fqn": "a.b.c", "key": "owner"})
    assert bus.published("tag.changed") == [{"fqn": "a.b.c", "key": "owner"}]
    assert EventBus().history == []


# ---------------------------------------------------------------- registry


def test_registry_register_get_all():
    reg = Registry()
    reg.register("service", "teams", "svc")
    reg.register("schedule_target", "job", "fn")
    assert reg.get("service", "teams") == "svc"
    assert reg.service("teams") == "svc"
    assert reg.get("service", "nope") is None
    assert reg.get("nokind", "x") is None
    assert reg.all("schedule_target") == {"job": "fn"}
    assert reg.all("authz") == {}
    with pytest.raises(ValueError):
        reg.register("bogus", "x", 1)
    reg.register("service", "teams", "svc2")  # replace with warning
    assert reg.get("service", "teams") == "svc2"
    reg.unregister("service", "teams")
    assert reg.get("service", "teams") is None


# ---------------------------------------------------------------- runs


async def test_runs_finish_publishes_frozen_payload():
    ctx = make_ctx()
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    payload = await runs.finish(
        ctx,
        target_type="job",
        target_id=7,
        target_name="nightly",
        run_id=42,
        state="succeeded",
        trigger="schedule",
        started_at=t0,
        finished_at=t0,
        outputs=["iceberg.demo.t"],
    )
    evt = assert_run_finished_once(ctx.bus, 42)
    assert evt is payload
    assert set(evt) == {
        "target_type",
        "target_id",
        "target_name",
        "run_id",
        "state",
        "trigger",
        "started_at",
        "finished_at",
        "error",
        "outputs",
        "owner",
        "team",
    }
    assert evt["started_at"] == "2026-01-01T00:00:00+00:00"
    assert evt["outputs"] == ["iceberg.demo.t"] and evt["error"] is None
    assert evt["owner"] is None and evt["team"] is None


async def test_runs_finish_carries_owner_and_team():
    ctx = make_ctx()
    await runs.finish(ctx, target_type="dag", target_id=1, target_name="d", run_id="r9", state="failed",
                      trigger="manual", started_at=None, finished_at=None, owner="eve.etl", team="data-eng")
    evt = assert_run_finished_once(ctx.bus, "r9")
    assert (evt["owner"], evt["team"]) == ("eve.etl", "data-eng")


async def test_runs_finish_duplicate_ignored_and_state_validated():
    ctx = make_ctx()
    kw = dict(target_type="dag", target_id=1, target_name="d", trigger="manual", started_at=None, finished_at=None)
    assert await runs.finish(ctx, run_id="r1", state="failed", error="x", **kw) is not None
    assert await runs.finish(ctx, run_id="r1", state="succeeded", **kw) is None
    assert assert_run_finished_once(ctx.bus, "r1")["state"] == "failed"
    with pytest.raises(ValueError):
        await runs.finish(ctx, run_id="r2", state="done", **kw)
    with pytest.raises(AssertionError):
        assert_run_finished_once(ctx.bus, "r2")
    with pytest.raises(AssertionError):
        assert_run_finished_once(EventBus(), "r1")
