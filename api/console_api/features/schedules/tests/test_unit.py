from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from console_api.features.schedules import cronutil
from console_api.features.schedules.planner import plan_due
from console_api.testing import FakeDb, app_client


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)


def test_validate_ok_and_bad() -> None:
    cronutil.validate("* * * * *")
    cronutil.validate("*/5 9-17 * * 1-5", "Europe/Paris")
    for bad in ("", "* * * *", "61 * * * *", "* * * * * *", "nope"):
        with pytest.raises(cronutil.CronError):
            cronutil.validate(bad)
    with pytest.raises(cronutil.CronError):
        cronutil.validate("* * * * *", "Mars/Olympus")


def test_next_in_timezone_and_dst() -> None:
    # 09:00 New York: EST (UTC-5) in January, EDT (UTC-4) in July
    assert cronutil.next_after("0 9 * * *", "America/New_York", utc(2025, 1, 10, 0, 0)) == utc(2025, 1, 10, 14, 0)
    assert cronutil.next_after("0 9 * * *", "America/New_York", utc(2025, 7, 10, 0, 0)) == utc(2025, 7, 10, 13, 0)
    assert cronutil.next_after("0 9 * * *", "UTC", utc(2025, 1, 10, 9, 0)) == utc(2025, 1, 11, 9, 0)


def test_plan_on_time_fires_once() -> None:
    now = utc(2025, 1, 1, 12, 0, 5)
    p = plan_due("* * * * *", "UTC", utc(2025, 1, 1, 12, 0), now, "skip")
    assert p.fire_for == utc(2025, 1, 1, 12, 0) and p.skipped_for is None
    assert p.next_run_at == utc(2025, 1, 1, 12, 1)


def test_plan_misfire_skip() -> None:
    now = utc(2025, 1, 1, 12, 10, 5)
    p = plan_due("* * * * *", "UTC", utc(2025, 1, 1, 12, 0), now, "skip")
    assert p.fire_for == utc(2025, 1, 1, 12, 10)  # the on-time one still fires
    assert p.skipped_for == utc(2025, 1, 1, 12, 0) and "10 missed" in (p.skipped_reason or "")
    assert p.next_run_at == utc(2025, 1, 1, 12, 11)


def test_plan_misfire_skip_nothing_on_time() -> None:
    now = utc(2025, 1, 1, 14, 10, 0)
    p = plan_due("0 * * * *", "UTC", utc(2025, 1, 1, 12, 0), now, "skip")
    assert p.fire_for is None and p.skipped_for == utc(2025, 1, 1, 12, 0)
    assert p.next_run_at == utc(2025, 1, 1, 15, 0)


def test_plan_misfire_run_once() -> None:
    now = utc(2025, 1, 1, 14, 0, 30)
    p = plan_due("0 * * * *", "UTC", utc(2025, 1, 1, 12, 0), now, "run_once")
    assert p.fire_for == utc(2025, 1, 1, 14, 0) and p.skipped_for is None
    now = utc(2025, 1, 1, 13, 30, 0)
    p = plan_due("0 * * * *", "UTC", utc(2025, 1, 1, 12, 0), now, "run_once")
    assert p.fire_for == utc(2025, 1, 1, 13, 0) and "collapsed" in (p.fire_reason or "")


def test_plan_catchup_cap() -> None:
    now = utc(2025, 6, 1) + timedelta(seconds=5)
    p = plan_due("* * * * *", "UTC", utc(2025, 1, 1), now, "skip")
    assert p.next_run_at > now


async def test_router_validation_and_targets() -> None:
    db = FakeDb()
    async with app_client(["schedules"], db=db, user="alice") as c:
        body = {"target_type": "job", "target_id": "1", "cron": "* * * * * *"}
        assert (await c.post("/api/v1/schedules/schedules", json=body)).status_code == 422
        body["cron"] = "bogus"
        assert (await c.post("/api/v1/schedules/schedules", json=body)).status_code == 422
        body.update(cron="* * * * *", timezone="Nope/Zone")
        assert (await c.post("/api/v1/schedules/schedules", json=body)).status_code == 422
        c.ctx.registry.register("schedule_target", "job", lambda *a: None)
        r = await c.get("/api/v1/schedules/targets")
        assert r.json() == {"items": [{"type": "job", "label": "Job"}], "total": 1}
        db.when(r"SELECT count", [{"count": 0}])
        r1 = await c.get("/api/v1/schedules")
        r2 = await c.get("/api/v1/schedules/")
        assert r1.status_code == 200 and r2.status_code == 200
        assert r1.json()["total"] == 0


def test_mv_schedule_matches_job_run_finished() -> None:
    from console_api.features.schedules import service

    assert "mv" in service._schedule_types_for("job")
    assert service._schedule_types_for("job")[0] == "job"
    assert service._schedule_types_for("dag") == ["dag"]


async def test_reconcile_orphans_replays_finished_job_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """A lost run.finished must not leave a fire open (it would block every later cron fire via max_concurrent)."""
    from console_api.features.schedules import service
    from console_api.testing import make_ctx

    rows = [{"target_run_id": "r1", "state": "succeeded", "started_at": utc(2025, 1, 1, 12, 0),
             "finished_at": utc(2025, 1, 1, 12, 0, 4), "error": None}]
    db = FakeDb().when(r"JOIN jobs_runs", rows)
    seen: list[dict] = []

    async def fake_handle(ctx, evt):  # noqa: ANN001
        seen.append(evt)
        return True

    monkeypatch.setattr(service, "handle_finished", fake_handle)
    assert await service.reconcile_orphans(make_ctx(db=db)) == 1
    assert seen[0]["target_type"] == "job" and seen[0]["run_id"] == "r1" and seen[0]["state"] == "succeeded"
    sql = db.executed[0][0]
    assert "'job', 'mv'" in sql and "f.state = 'fired'" in sql
