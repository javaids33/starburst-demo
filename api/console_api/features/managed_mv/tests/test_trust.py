from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from console_api.features.managed_mv import trust
from console_api.testing.db import FakeDb, make_ctx

NOW = datetime(2026, 1, 1, 2, 47, tzinfo=UTC)


def d(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict(
        now=NOW, live_version=3, last={"state": "succeeded", "finished_at": NOW - timedelta(minutes=4)},
        last_ok_at=NOW - timedelta(minutes=4), sources_changed=False,
        next_at=NOW + timedelta(hours=3, minutes=13), sla={"state": "ok"},
    )
    base.update(kw)
    return trust.decide(**base)


def test_humanize() -> None:
    assert [trust.humanize(x) for x in (5, 240, 3 * 3600 + 720, 90000, 86400)] == ["5s", "4m", "3h 12m", "1d 1h", "1d"]


def test_trustworthy_summary_matches_the_ui_sentence() -> None:
    t = d()
    assert t["verdict"] == "trustworthy" and t["label"] == "Trustworthy"
    assert t["summary"] == "Fresh, refreshed 4m ago, next refresh 06:00 UTC in 3h 13m, SLA ok"
    assert t["serving_version"] == 3 and t["age_s"] == 240


def test_trustworthy_when_refresh_just_due_never_prints_none() -> None:
    t = d(next_at=NOW - timedelta(seconds=20), sla=None)
    assert t["verdict"] == "trustworthy"
    assert t["summary"] == "Fresh, refreshed 4m ago, next refresh due now"


def test_manual_when_no_schedule() -> None:
    t = d(next_at=None, sla=None)
    assert t["verdict"] == "manual" and "manual only" in t["summary"]


def test_stale_when_sources_changed_shows_when() -> None:
    t = d(sources_changed=True)
    assert t["verdict"] == "stale"
    assert "refresh pending 06:00 UTC in 3h 13m" in t["summary"] and "source tables changed" in t["summary"]
    assert d(sources_changed=True, next_at=None)["summary"].count("no refresh scheduled") == 1


def test_stale_when_overdue_or_sla_breached_or_never_refreshed() -> None:
    assert d(next_at=NOW - timedelta(minutes=10))["verdict"] == "stale"
    assert d(next_at=NOW - timedelta(seconds=30))["verdict"] == "trustworthy"  # inside the grace window
    assert d(sla={"state": "breached"})["verdict"] == "stale"
    assert d(sla={"state": "at_risk"})["verdict"] == "trustworthy"
    t = d(live_version=0, last=None, last_ok_at=None)
    assert t["verdict"] == "stale" and "never refreshed" in t["reasons"]


def test_failing_keeps_serving_last_good_version() -> None:
    t = d(last={"state": "failed", "finished_at": NOW - timedelta(minutes=1), "error": "boom"})
    assert t["verdict"] == "failing"
    assert "still serving v3 (last good)" in t["summary"] and "boom" in t["summary"]


def test_refreshing_wins() -> None:
    assert d(last={"state": "running"}, sources_changed=True)["verdict"] == "refreshing"


def test_unchecked_sources_noted() -> None:
    t = d(sources_changed=None)
    assert t["verdict"] == "trustworthy" and "source snapshots not checked" in t["reasons"]


@pytest.mark.parametrize("has_dag", [False, True])
async def test_schedule_info_picks_earliest_of_own_and_dag(has_dag: bool) -> None:
    own = {"id": "s1", "name": "mv:x", "cron": "0 6 * * *", "timezone": "UTC", "next_run_at": NOW + timedelta(hours=3)}
    dag = {"id": "s2", "name": "dag:n", "cron": "0 3 * * *", "timezone": "UTC", "dag_name": "nightly",
           "next_run_at": NOW + timedelta(minutes=13)}
    db = FakeDb().when(r"target_type = 'mv'", [own])
    if has_dag:
        db.when(r"target_type = 'dag'", [dag])
    ctx = make_ctx(db=db)
    got = await trust.schedule_info(ctx, {"id": 7, "job_id": "j1"})
    assert got is not None and got["type"] == ("dag" if has_dag else "mv")
    assert got["next_run_at"] == (dag if has_dag else own)["next_run_at"]


async def test_schedule_info_none_and_survives_missing_tables() -> None:
    class Boom(FakeDb):
        async def fetch(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("no such table")

    ctx = make_ctx(db=Boom())
    assert await trust.schedule_info(ctx, {"id": 1, "job_id": "j"}) is None
    assert await trust.sla_info(ctx, "a.b.c") is None
