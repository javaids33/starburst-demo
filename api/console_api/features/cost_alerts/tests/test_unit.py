"""Unit tests: decision math, validation, idempotent recording, worker and API with FakeDb (no Postgres)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import HTTPException

from console_api.features.cost_alerts import store
from console_api.features.cost_alerts.evaluate import (
    budget_decision,
    evaluate,
    query_decision,
    spike_decision,
)
from console_api.features.cost_alerts.worker import run as worker_run
from console_api.testing import FakeDb, app_client, make_ctx

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)  # 12h into the UTC day -> projection doubles today's spend
TODAY = NOW.date()


class FakeIncidents:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def open(self, kind, title, severity="warning", fqn=None, detail=None, dedup_key=None, source_feature=None):
        self.calls.append({"kind": kind, "title": title, "severity": severity, "dedup_key": dedup_key,
                           "source_feature": source_feature, "detail": detail or {}})  # fmt: skip
        return {}


def _rule(**kw: Any) -> dict[str, Any]:
    base = {"id": 7, "scope": "cluster", "scope_value": "", "kind": "daily_budget", "threshold": 10.0, "enabled": True}
    base.update(kw)
    return base


def _unique_inserts(db_state: set[tuple[Any, ...]]):
    """Stateful stand-in for INSERT ... ON CONFLICT (rule_id, day, scope_value) DO NOTHING RETURNING id."""

    def fn(sql: str, args: tuple[Any, ...]) -> list[dict[str, Any]]:
        key = (args[0], args[1], args[2])
        if key in db_state:
            return []
        db_state.add(key)
        return [{"id": len(db_state)}]

    return fn


# ---------------------------------------------------------------- decision math


def test_projection_extrapolates_to_full_day():
    assert spike_decision(12.0, [10.0] * 14, NOW, 3.0)[0] == pytest.approx(24.0)


def test_spike_only_above_multiple_of_median():
    hist = [10.0] * 14
    # projected = 2 x spend at noon: 3x median = 30 -> 15 spend (30.0) is not above, 16 (32.0) is
    assert spike_decision(15.0, hist, NOW, 3.0)[2] is False
    projected, median, fires = spike_decision(16.0, hist, NOW, 3.0)
    assert fires and projected == pytest.approx(32.0) and median == 10.0


def test_zero_baseline_never_fires():
    assert spike_decision(100.0, [0.0] * 14, NOW, 3.0)[2] is False


def test_projection_floor_avoids_midnight_extrapolation():
    just_after_midnight = datetime(2026, 12, 18, 0, 1, tzinfo=UTC)
    assert spike_decision(1.0, [10.0] * 14, just_after_midnight, 3.0)[0] == pytest.approx(24.0)


def test_simple_decisions():
    assert budget_decision(10.01, 10.0) and not budget_decision(10.0, 10.0)
    assert query_decision(5.5, 5.0) and not query_decision(5.0, 5.0)


# ---------------------------------------------------------------- validation


@pytest.mark.parametrize(
    "scope,value,kind",
    [
        ("cluster", "x", "daily_budget"),
        ("user", "a", "monthly_budget_pct"),
        ("galaxy", "", "daily_budget"),
        ("team", "", "weekly"),
    ],  # fmt: skip
)
def test_invalid_rules_rejected(scope, value, kind):
    with pytest.raises(HTTPException) as e:
        store.validate_rule(scope, value, kind)
    assert e.value.status_code == 422


def test_valid_rule_normalises_value():
    assert store.validate_rule("cluster", None, "daily_spike") == ""
    assert store.validate_rule("team", " finance ", "monthly_budget_pct") == "finance"


# ---------------------------------------------------------------- evaluation


async def test_daily_budget_fires_once_per_day():
    db = FakeDb()
    db.when(r"FROM cost_alerts_rules", [_rule()])
    db.when(r"FROM cost_model_query WHERE end_time", [{"subject": "", "day": TODAY, "cost": 12.0}])
    db.when(r"INSERT INTO cost_alerts_alerts", _unique_inserts(set()))
    inc = FakeIncidents()
    ctx = make_ctx(db=db)
    ctx.registry.register("service", "incidents", inc)

    first = await evaluate(ctx, now=NOW)
    second = await evaluate(ctx, now=NOW)
    assert first == {"rules": 1, "alerts": 1}
    assert second == {"rules": 1, "alerts": 0}
    assert len(inc.calls) == 1
    call = inc.calls[0]
    assert call["kind"] == "cost" and call["source_feature"] == "cost_alerts"
    assert call["dedup_key"] == f"cost:7:{TODAY.isoformat()}:"
    assert call["detail"]["observed"] == 12.0


async def test_under_budget_no_alert():
    db = FakeDb().when(r"FROM cost_alerts_rules", [_rule(threshold=10.0)])
    db.when(r"FROM cost_model_query WHERE end_time", [{"subject": "", "day": TODAY, "cost": 9.99}])
    assert await evaluate(make_ctx(db=db), now=NOW) == {"rules": 1, "alerts": 0}
    assert not db.calls("INSERT INTO cost_alerts_alerts")


async def test_daily_spike_uses_trailing_median_and_team_view():
    history = [{"subject": "finance", "day": TODAY - timedelta(days=d), "cost": 10.0} for d in range(1, 15)]
    rows = history + [{"subject": "finance", "day": TODAY, "cost": 16.0}]
    rule = _rule(id=3, scope="team", scope_value="finance", kind="daily_spike", threshold=3.0)
    db = FakeDb().when(r"FROM cost_alerts_rules", [rule]).when(r"FROM chargeback_team_daily", rows)
    db.when(r"INSERT INTO cost_alerts_alerts", _unique_inserts(set()))
    assert await evaluate(make_ctx(db=db), now=NOW) == {"rules": 1, "alerts": 1}
    ins = db.calls("INSERT INTO cost_alerts_alerts")[0][1]
    assert ins[:3] == (3, TODAY, "finance") and ins[3] == pytest.approx(32.0)


async def test_daily_spike_below_multiple_is_silent():
    history = [{"subject": "", "day": TODAY - timedelta(days=d), "cost": 10.0} for d in range(1, 15)]
    rows = history + [{"subject": "", "day": TODAY, "cost": 14.0}]  # projected 28 < 30
    db = FakeDb().when(r"FROM cost_alerts_rules", [_rule(kind="daily_spike", threshold=3.0)])
    db.when(r"FROM cost_model_query WHERE end_time", rows)
    assert await evaluate(make_ctx(db=db), now=NOW) == {"rules": 1, "alerts": 0}


async def test_query_cost_fires_for_expensive_query_in_last_hour():
    row = {
        "query_id": "q-big",
        "subject": "",
        "user_name": "alice",
        "cost": 7.5,
        "end_time": NOW - timedelta(minutes=5),
    }
    rule = _rule(kind="query_cost", threshold=5.0)
    db = FakeDb().when(r"FROM cost_alerts_rules", [rule]).when(r"FROM cost_model_query c LEFT JOIN", [row])
    db.when(r"INSERT INTO cost_alerts_alerts", _unique_inserts(set()))
    inc = FakeIncidents()
    ctx = make_ctx(db=db)
    ctx.registry.register("service", "incidents", inc)
    assert await evaluate(ctx, now=NOW) == {"rules": 1, "alerts": 1}
    assert inc.calls[0]["detail"]["query_id"] == "q-big"
    assert db.calls("cost_model_query c LEFT JOIN")[0][1][0] == NOW - timedelta(hours=1)


async def test_monthly_budget_pct_uses_budget_view():
    budgets = [
        {"team": "finance", "period": "2026-12", "cost_usd": 85.0, "budget": 100.0, "pct": 85.0},
        {"team": "etl", "period": "2026-12", "cost_usd": 79.0, "budget": 100.0, "pct": 79.0},
    ]
    rule = _rule(id=9, scope="team", kind="monthly_budget_pct", threshold=80.0)
    db = FakeDb().when(r"FROM cost_alerts_rules", [rule]).when(r"FROM chargeback_budget_alerts", budgets)
    db.when(r"INSERT INTO cost_alerts_alerts", _unique_inserts(set()))
    assert await evaluate(make_ctx(db=db), now=NOW) == {"rules": 1, "alerts": 1}
    assert db.calls("INSERT INTO cost_alerts_alerts")[0][1][2] == "finance"


async def test_worker_pass_runs_without_incidents_service():
    db = FakeDb().when(r"FROM cost_alerts_rules", [_rule(threshold=1.0)])
    db.when(r"FROM cost_model_query WHERE end_time", [{"subject": "", "day": TODAY, "cost": 5.0}])
    db.when(r"INSERT INTO cost_alerts_alerts", _unique_inserts(set()))
    ctx = make_ctx(db=db)  # no 'incidents' service registered: alert still recorded
    assert await evaluate(ctx, now=NOW) == {"rules": 1, "alerts": 1}
    assert callable(worker_run)


# ---------------------------------------------------------------- API


async def test_api_rules_crud_and_validation():
    rule_row = {"id": 1, "scope": "cluster", "scope_value": "", "kind": "daily_budget", "threshold": 10.0,
                "enabled": True}  # fmt: skip
    db = FakeDb().when(r"FROM cost_alerts_rules", [rule_row])
    db.when(r"INSERT INTO cost_alerts_rules", [rule_row]).when(r"DELETE FROM cost_alerts_rules", rowcount=1)
    db.when(r"FROM cost_alerts_alerts a JOIN", [{"id": 4, "rule_id": 1, "day": TODAY, "observed": 12.0}])
    db.when(r"count\(\*\) FROM cost_alerts_alerts", [{"count": 1}])
    ctx = make_ctx(db=db, admins="root")
    async with app_client(["cost_alerts", "cost_model", "teams", "chargeback"], ctx=ctx, user="root") as c:
        assert (await c.get("/api/v1/cost_alerts/rules")).json()["total"] == 1
        body = {"scope": "cluster", "scope_value": "", "kind": "daily_budget", "threshold": 10}
        assert (await c.post("/api/v1/cost_alerts/rules", json=body)).status_code == 201
        bad = {**body, "scope": "cluster", "scope_value": "x"}
        assert (await c.post("/api/v1/cost_alerts/rules", json=bad)).status_code == 422
        assert (await c.delete("/api/v1/cost_alerts/rules/1")).json() == {"deleted": 1}
        alerts = (await c.get("/api/v1/cost_alerts/alerts?rule_id=1")).json()
        assert alerts["total"] == 1 and alerts["items"][0]["observed"] == 12.0


async def test_api_writes_require_admin():
    ctx = make_ctx(db=FakeDb(), admins="root")
    async with app_client(["cost_alerts", "cost_model", "teams", "chargeback"], ctx=ctx, user="bob") as c:
        body = {"scope": "cluster", "kind": "daily_budget", "threshold": 10}
        assert (await c.post("/api/v1/cost_alerts/rules", json=body)).status_code in (401, 403)
        assert (await c.get("/api/v1/cost_alerts/rules")).status_code == 200
