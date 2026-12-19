"""Scheduler behaviour against real Postgres (skipped without CONSOLE_TEST_DATABASE_URL)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from console_api.core import runs
from console_api.features.schedules import service
from console_api.testing import make_ctx

pytestmark = pytest.mark.pg_features("schedules")


class Target:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], str]] = []

    async def __call__(self, ctx: Any, target_id: str, params: dict[str, Any], trigger: str) -> str:
        if target_id == "gone":
            raise LookupError("job gone")
        self.calls.append((target_id, params, trigger))
        return f"run-{len(self.calls)}"


@pytest.fixture
def ctx_t(pg_db: Any) -> tuple[Any, Target]:
    ctx = make_ctx(db=pg_db)
    t = Target()
    ctx.registry.register("schedule_target", "job", t)
    return ctx, t


async def _make(ctx: Any, **kw: Any) -> dict[str, Any]:
    data = {"target_type": "job", "target_id": "7", "cron": "* * * * *", "name": "s1", **kw}
    return await service.create_schedule(ctx, data, owner="alice")


async def _due(ctx: Any, sid: Any, when: datetime) -> None:
    await ctx.db.execute("UPDATE schedules_schedules SET next_run_at = %s WHERE id = %s", when, sid)


async def _fires(ctx: Any, sid: Any) -> list[dict[str, Any]]:
    return await ctx.db.fetch("SELECT * FROM schedules_fires WHERE schedule_id = %s ORDER BY scheduled_for", sid)


async def test_two_racing_workers_fire_once_per_minute(ctx_t: Any) -> None:
    ctx, t = ctx_t
    s = await _make(ctx, max_concurrent=10)
    base = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
    fired = 0
    for i in range(5):  # five consecutive minutes, two workers racing each minute
        now = base + timedelta(minutes=i, seconds=3)
        await _due(ctx, s["id"], base + timedelta(minutes=i))
        await asyncio.gather(service.tick(ctx, now), service.tick(ctx, now))
        fired += 1
        assert len(t.calls) == fired
    rows = await _fires(ctx, s["id"])
    assert len(rows) == 5 and {r["state"] for r in rows} == {"fired"}
    assert len({r["scheduled_for"] for r in rows}) == 5
    cur = await ctx.db.fetchrow("SELECT * FROM schedules_schedules WHERE id = %s", s["id"])
    assert cur["next_run_at"] == base + timedelta(minutes=5)
    assert [e for e in ctx.bus.published("schedule.fired")][0]["target_id"] == "7"


async def test_next_in_schedule_timezone(ctx_t: Any) -> None:
    ctx, _ = ctx_t
    s = await _make(ctx, cron="0 9 * * *", timezone="America/New_York")
    n = s["next_run_at"]
    assert n.astimezone(UTC).hour in (13, 14)
    assert n.astimezone(UTC).minute == 0


async def test_misfire_policies(ctx_t: Any) -> None:
    ctx, t = ctx_t
    a = await _make(ctx, name="skip", cron="0 * * * *", misfire_policy="skip")
    b = await _make(ctx, name="once", cron="0 * * * *", misfire_policy="run_once", target_id="8")
    start = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
    await _due(ctx, a["id"], start)
    await _due(ctx, b["id"], start)
    await service.tick(ctx, start + timedelta(hours=3, minutes=30))
    fa, fb = await _fires(ctx, a["id"]), await _fires(ctx, b["id"])
    assert [r["state"] for r in fa] == ["skipped"] and "misfire" in fa[0]["reason"]
    assert [r["state"] for r in fb] == ["fired"]
    assert [c[0] for c in t.calls] == ["8"]
    for sid in (a["id"], b["id"]):
        cur = await ctx.db.fetchrow("SELECT next_run_at FROM schedules_schedules WHERE id = %s", sid)
        assert cur["next_run_at"] == start + timedelta(hours=4)


async def test_missing_target_and_uninstalled_type(ctx_t: Any) -> None:
    ctx, _ = ctx_t
    a = await _make(ctx, target_id="gone", name="gone")
    b = await _make(ctx, target_type="dag", name="dagless")
    now = datetime(2030, 1, 1, 12, 0, 2, tzinfo=UTC)
    for s in (a, b):
        await _due(ctx, s["id"], now.replace(second=0))
    await service.tick(ctx, now)
    assert (await _fires(ctx, a["id"]))[0]["state"] == "skipped"
    assert "not found" in (await _fires(ctx, a["id"]))[0]["reason"]
    assert (await _fires(ctx, b["id"]))[0]["state"] == "skipped"
    assert "not installed" in (await _fires(ctx, b["id"]))[0]["reason"]


async def test_max_concurrent_skips(ctx_t: Any) -> None:
    ctx, t = ctx_t
    s = await _make(ctx, max_concurrent=1)
    t0 = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
    await _due(ctx, s["id"], t0)
    await service.tick(ctx, t0 + timedelta(seconds=1))
    await service.tick(ctx, t0 + timedelta(minutes=1, seconds=1))  # previous fire still open
    rows = await _fires(ctx, s["id"])
    assert [r["state"] for r in rows] == ["fired", "skipped"] and len(t.calls) == 1


def _finish(ctx: Any, run_id: str, state: str, secs: float = 4.0) -> dict[str, Any]:
    st = datetime.now(UTC)
    return {"target_type": "job", "target_id": "7", "target_name": "j", "run_id": run_id, "state": state,
            "trigger": "cron", "started_at": st.isoformat(), "finished_at": (st + timedelta(seconds=secs)).isoformat(),
            "error": "boom" if state == "failed" else None, "outputs": []}


async def test_run_finished_updates_fire_and_estimates(ctx_t: Any) -> None:
    ctx, t = ctx_t
    s = await _make(ctx)
    t0 = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
    for i in range(3):
        await _due(ctx, s["id"], t0 + timedelta(minutes=i))
        await service.tick(ctx, t0 + timedelta(minutes=i, seconds=1))
        assert await service.handle_finished(ctx, _finish(ctx, f"run-{i + 1}", "succeeded", secs=10 + 10 * i))
    rows = await _fires(ctx, s["id"])
    assert [r["state"] for r in rows] == ["succeeded"] * 3
    assert rows[0]["duration_s"] == pytest.approx(10.0)
    cur = await ctx.db.fetchrow("SELECT * FROM schedules_schedules WHERE id = %s", s["id"])
    assert cur["est_duration_s"] == 20 and cur["consecutive_failures"] == 0
    assert not await service.handle_finished(ctx, _finish(ctx, "run-1", "succeeded"))  # already closed
    assert not await service.handle_finished(ctx, _finish(ctx, "nope", "succeeded"))
    v = await ctx.db.fetch("SELECT * FROM schedules_fires_v")
    assert len(v) == 3 and v[0]["schedule_name"] == "s1"


async def test_run_finished_via_real_runs_finish(ctx_t: Any) -> None:
    ctx, _ = ctx_t
    s = await _make(ctx)
    await _due(ctx, s["id"], datetime(2030, 1, 1, tzinfo=UTC))
    await service.tick(ctx, datetime(2030, 1, 1, 0, 0, 1, tzinfo=UTC))
    evt = await runs.finish(ctx, target_type="job", target_id="7", target_name="j", run_id="run-1", state="failed",
                            trigger="cron", started_at=datetime.now(UTC), finished_at=datetime.now(UTC), error="x")
    assert evt and await service.handle_finished(ctx, evt)
    assert (await _fires(ctx, s["id"]))[0]["state"] == "failed"


async def test_auto_pause_at_failure_limit_opens_incident(ctx_t: Any) -> None:
    ctx, t = ctx_t
    opened: list[tuple[Any, ...]] = []

    class Inc:
        async def open(self, *a: Any, **k: Any) -> None:
            opened.append(a)

    ctx.registry.register("service", "incidents", Inc())
    s = await _make(ctx, failure_limit=2, max_concurrent=5)
    t0 = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
    for i in range(2):
        await _due(ctx, s["id"], t0 + timedelta(minutes=i))
        await service.tick(ctx, t0 + timedelta(minutes=i, seconds=1))
        await service.handle_finished(ctx, _finish(ctx, f"run-{i + 1}", "failed"))
    cur = await ctx.db.fetchrow("SELECT * FROM schedules_schedules WHERE id = %s", s["id"])
    assert cur["enabled"] is False and cur["consecutive_failures"] == 2
    assert len(opened) == 1 and opened[0][0] == "schedule_paused"
    await service.tick(ctx, t0 + timedelta(minutes=5))  # paused: nothing fires
    assert len(t.calls) == 2
    resumed = await service.resume(ctx, s["id"])
    assert resumed["enabled"] and resumed["consecutive_failures"] == 0


async def test_stale_fire_marked_failed(ctx_t: Any) -> None:
    ctx, _ = ctx_t
    s = await _make(ctx)
    t0 = datetime(2030, 1, 1, tzinfo=UTC)
    await _due(ctx, s["id"], t0)
    await service.tick(ctx, t0 + timedelta(seconds=1))
    assert await service.expire_stale(ctx, t0 + timedelta(hours=25)) == 1
    r = (await _fires(ctx, s["id"]))[0]
    assert r["state"] == "failed" and r["reason"] == "no run.finished received"


async def test_run_now_leaves_next_run_and_upsert(ctx_t: Any) -> None:
    ctx, t = ctx_t
    s = await _make(ctx)
    fire = await service.run_now(ctx, s["id"])
    assert fire["state"] == "fired" and t.calls[0][2] == "manual"
    cur = await ctx.db.fetchrow("SELECT * FROM schedules_schedules WHERE id = %s", s["id"])
    assert cur["next_run_at"] == s["next_run_at"]
    u1 = await service.upsert_for_target(ctx, "job", 9, "0 3 * * *", target_name="nightly")
    u2 = await service.upsert_for_target(ctx, "job", 9, "0 4 * * *", target_name="nightly")
    assert u1["id"] == u2["id"] and u2["cron"] == "0 4 * * *"
    assert len(await service.list_for_target(ctx, "job", 9)) == 1
    assert await service.pause_for_target(ctx, "job", 9) == 1


async def test_worker_loop_end_to_end(ctx_t: Any) -> None:
    from console_api.features.schedules import worker

    ctx, t = ctx_t
    s = await _make(ctx)
    await _due(ctx, s["id"], datetime.now(UTC) - timedelta(seconds=1))
    task = asyncio.create_task(worker.run(ctx, tick_s=0.2))
    try:
        for _ in range(50):
            await asyncio.sleep(0.1)
            if t.calls:
                break
        assert t.calls
        await runs.finish(ctx, target_type="job", target_id="7", target_name="j", run_id="run-1",
                          state="succeeded", trigger="cron", started_at=datetime.now(UTC),
                          finished_at=datetime.now(UTC))
        for _ in range(50):
            await asyncio.sleep(0.1)
            if (await _fires(ctx, s["id"]))[0]["state"] == "succeeded":
                break
        assert (await _fires(ctx, s["id"]))[0]["state"] == "succeeded"
    finally:
        task.cancel()


async def test_list_estimates_duration_from_fire_history(ctx_t: Any) -> None:
    import importlib

    router = importlib.import_module("console_api.features.schedules.router")

    ctx, _ = ctx_t
    s = await _make(ctx)
    base = datetime(2030, 1, 1, tzinfo=UTC)
    for i, d in enumerate((10.0, 30.0, 20.0)):
        await ctx.db.execute(
            "INSERT INTO schedules_fires (schedule_id, scheduled_for, fired_at, state, duration_s, finished_at) "
            "VALUES (%s,%s,%s,'failed',%s,%s)",
            s["id"], base + timedelta(minutes=i), base + timedelta(minutes=i), d, base + timedelta(minutes=i),
        )
    out = await router._list(ctx, None, None, None, 10, 0)
    assert out["items"][0]["est_duration_s"] == 20
