"""Unit tests: evaluation rules, worker tick and API with FakeDb."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from starkey_api.features.gov_audience_flagging.worker import evaluate, exceeds, tick
from starkey_api.testing import FakeDb, app_client, make_ctx

POLICY = {"pii": "team", "restricted": "team", "internal": "org"}
READ = {"user_name": "svc", "source": "tableau", "client_tags": ["tableau"], "fqn": "iceberg.s.t",
        "column_name": "email", "sensitivity": "pii", "last_seen": datetime(2026, 1, 1, tzinfo=UTC)}


def test_exceeds_ordering():
    assert exceeds("org", "team") and exceeds("external", "org")
    assert not exceeds("team", "team") and not exceeds("org", "org")


def test_evaluate_org_consumer_flagged_team_not():
    org = {"id": 1, "name": "Sales board", "audience_scope": "org"}
    team = {"id": 2, "name": "Team board", "audience_scope": "team"}
    assert evaluate(READ, org, POLICY, True)["label"] == "Sales board"
    assert evaluate(READ, team, POLICY, True) is None
    assert evaluate({**READ, "sensitivity": "internal"}, org, POLICY, True) is None


def test_evaluate_unregistered_service_account():
    assert evaluate(READ, None, POLICY, False)["reason"] == "unregistered consumer"
    assert evaluate(READ, None, POLICY, True) is None


class Impact:
    async def match_consumer(self, user, source, tags):  # noqa: ANN001
        return {"id": 1, "name": "Sales board", "audience_scope": "org"} if "tableau" in tags else None


class Incidents:
    def __init__(self) -> None:
        self.opened: list[dict[str, Any]] = []
        self.resolved: list[str] = []

    async def open(self, **kw: Any) -> dict[str, Any]:
        self.opened.append(kw)
        return kw

    async def resolve(self, **kw: Any) -> list[Any]:
        self.resolved.append(kw["dedup_key"])
        return []


def _ctx(inserted: bool):
    db = (
        FakeDb()
        .when("FROM gov_sensitive_reads_v", [READ])
        .when(
            "FROM gov_audience_flagging_policy",
            [{"sensitivity": k, "max_audience_scope": v} for k, v in POLICY.items()],
        )
        .when("INSERT INTO gov_audience_flagging_flags", [{"id": 7, "status": "open", "inserted": inserted}])
    )
    ctx = make_ctx(db=db)
    ctx.registry.register("service", "impact_analysis", Impact())
    inc = Incidents()
    ctx.registry.register("service", "incidents", inc)
    return ctx, db, inc


async def test_tick_new_flag_opens_one_incident():
    ctx, db, inc = _ctx(True)
    assert await tick(ctx) == 1
    assert len(inc.opened) == 1
    assert inc.opened[0]["kind"] == "sensitive_exposure" and inc.opened[0]["dedup_key"] == "audience:7"


async def test_tick_existing_flag_no_incident():
    ctx, db, inc = _ctx(False)
    assert await tick(ctx) == 0 and inc.opened == []


async def test_api_waive_and_policy_admin():
    db = FakeDb().when("UPDATE gov_audience_flagging_flags", [{"id": 3, "status": "waived"}])
    feats = ["gov_tags", "gov_sensitive_reads", "gov_audience_flagging"]
    async with app_client(feats, db=db, user="alice", admins="root") as c:
        r = await c.post("/api/v1/gov_audience_flagging/flags/3/waive", json={"reason": "approved"})
        assert r.status_code == 200 and r.json()["status"] == "waived"
        r = await c.post("/api/v1/gov_audience_flagging/flags/3/waive", json={"reason": " "})
        assert r.status_code == 422
        r = await c.put(
            "/api/v1/gov_audience_flagging/policy",
            json={"items": [{"sensitivity": "pii", "max_audience_scope": "org"}]},
        )
        assert r.status_code == 403
