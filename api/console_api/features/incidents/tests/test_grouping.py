"""Incidents at scale: noise hiding, team attribution, filters and grouped counts."""

from __future__ import annotations

from typing import Any

import pytest

from console_api.features.incidents import grouping
from console_api.features.incidents.service import IncidentsService
from console_api.features.teams.resolution import Mapping, build_state
from console_api.testing import FakeDb, app_client, make_ctx

pg = pytest.mark.pg_features("incidents")


def test_noise_text_matches_prefixes_at_word_start_only():
    assert grouping.is_noise_text("iceberg.accept_s1.accept_s1_mv")
    assert grouping.is_noise_text("iceberg.scratch_rel9.t")
    assert grouping.is_noise_text(None, "test_bot")
    assert grouping.is_noise_text("write:iceberg.analytics.x", "TEST_user")
    assert not grouping.is_noise_text("iceberg.analytics.latest_orders", "alice")
    assert not grouping.is_noise_text("iceberg.sales.contest_results")
    assert not grouping.is_noise_text(None, None)


def test_team_of_prefers_explicit_then_user_resolution_then_unassigned():
    state = build_state(["finance", "data-eng"], [("fin.fox", "finance")], [Mapping("data-eng", "user", "eve.etl")])
    assert grouping.team_of(state, "fin.fox") == "finance"
    assert grouping.team_of(state, "eve.etl") == "data-eng"
    assert grouping.team_of(state, "nobody") == "Unassigned"
    assert grouping.team_of(state, None) == "Unassigned"
    assert grouping.team_of(state, "fin.fox", "explicit") == "explicit"
    assert grouping.team_of(None, "fin.fox") == "Unassigned"


def test_filters_hide_noise_by_default_and_show_on_toggle():
    hidden = grouping.Filters(status="active", kind="write_failed", severity="critical", fqn="iceberg", q="x")
    assert "NOT (" in hidden.where and grouping.NOISE_REGEX in hidden.where
    assert hidden.args == ["write_failed", "critical", "iceberg", "x", "x"]
    shown = grouping.Filters(show_noise=True)
    assert grouping.NOISE_REGEX not in shown.where
    assert grouping.NOISE_REGEX not in hidden.where_with_noise


async def test_list_endpoint_default_hides_noise_and_reports_hidden_count():
    db = (
        FakeDb()
        .when(r"SELECT count\(\*\) FROM incidents_incidents WHERE .* AND \(lower", [{"count": 7}])
        .when(r"SELECT count\(\*\) FROM incidents_incidents WHERE (?!.*AND \(lower)", [{"count": 1}])
        .when(
            r"SELECT \*, ",
            [
                {
                    "id": 1,
                    "fqn": "iceberg.analytics.t",
                    "kind": "write_failed",
                    "severity": "critical",
                    "title": "t",
                    "detail": {},
                    "status": "open",
                    "noise": False,
                    "inc_user": "fin.fox",
                    "inc_team": None,
                }
            ],
        )
        .when("FROM teams_teams", [{"id": 1, "name": "finance"}])
        .when("FROM teams_members", [{"user_name": "fin.fox", "team": "finance"}])
    )
    ctx = make_ctx(db=db)
    async with app_client(["incidents"], ctx=ctx) as c:
        r = await c.get("/api/v1/incidents", params={"status": "active"})
        body = r.json()
        assert r.status_code == 200, r.text
        assert body["noise_hidden"] == 7 and body["show_noise"] is False
        assert [i["noise"] for i in body["items"]] == [False]
        listing = db.calls(r"SELECT \*, ")[0][0]
        assert "NOT (lower" in listing
        r = await c.get("/api/v1/incidents", params={"show_noise": "true"})
        assert r.json()["noise_hidden"] == 0
        assert "NOT (lower" not in db.calls(r"SELECT \*, ")[-1][0]


async def test_summary_endpoint_shapes_buckets_and_teams():
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    agg = {"incidents": 3, "occurrences": 9, "open": 2, "critical": 1, "last_seen_at": now}
    db = (
        FakeDb()
        .when(r"AS k, ", [{"k": "write_failed", **agg}])
        .when(r"AS team, .* AS u,", [{"team": None, "u": "fin.fox", **agg}, {"team": None, "u": None, **agg}])
        .when(r"^SELECT count\(\*\) AS incidents", [agg])
        .when(r"^SELECT count\(\*\) FROM", [{"count": 4}])
    )
    ctx = make_ctx(db=db)
    state = build_state(["finance"], [("fin.fox", "finance")], [])

    async def fake_state() -> Any:
        return state

    class Teams:
        load_state = staticmethod(fake_state)

    ctx.registry.register("service", "teams", Teams())
    async with app_client(["incidents"], ctx=ctx) as c:
        r = await c.get("/api/v1/incidents/summary", params={"object_level": "schema", "limit": 5})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["kind"][0]["kind"] == "write_failed" and body["kind"][0]["occurrences"] == 9
        assert body["object_level"] == "schema" and "object" in body["object"][0]
        assert {t["team"]: t["incidents"] for t in body["team"]} == {"finance": 3, "Unassigned": 3}
        assert body["totals"]["noise_hidden"] == 4 and body["totals"]["show_noise"] is False
        assert (await c.get("/api/v1/incidents/summary", params={"object_level": "bogus"})).status_code == 422


# ---- real Postgres: SQL semantics of noise, team and grouping ----


async def _seed(svc: IncidentsService) -> None:
    rows = [
        ("write_failed", "iceberg.analytics.orders", "critical", {"user": "fin.fox"}),
        ("write_failed", "iceberg.analytics.orders_daily", "warning", {"user": "fin.fox"}),
        ("write_failed", "iceberg.accept_s1.t", "warning", {"user": "admin"}),
        ("refresh_failed", "iceberg.scratch_x.mv", "warning", {}),
        ("run_failed", "iceberg.sales.latest_orders", "warning", {"user": "test_runner"}),
        ("anomaly", "iceberg.sales.latest_orders", "info", {"team": "growth"}),
        ("sla_breach", None, "critical", {"owner": "eve.etl"}),
    ]
    for i, (kind, fqn, sev, detail) in enumerate(rows):
        await svc.open(kind, f"{kind} {i}", sev, fqn=fqn, detail=detail, dedup_key=f"k{i}")


@pg
async def test_pg_noise_team_and_grouping(pg_db: Any) -> None:
    ctx = make_ctx(db=pg_db)
    svc = IncidentsService(ctx)
    await _seed(svc)

    state = build_state(["finance", "data-eng"], [("fin.fox", "finance")], [Mapping("data-eng", "user", "eve.etl")])

    async def fake_state() -> Any:
        return state

    class Teams:
        load_state = staticmethod(fake_state)

    ctx.registry.register("service", "teams", Teams())
    async with app_client(["incidents"], ctx=ctx) as c:
        body = (await c.get("/api/v1/incidents")).json()
        # accept_s1, scratch_x and the test_runner user are noise; latest_orders (anomaly) is not
        assert body["total"] == 4 and body["noise_hidden"] == 3
        assert all(not i["noise"] for i in body["items"])
        everything = (await c.get("/api/v1/incidents", params={"show_noise": "true"})).json()
        assert everything["total"] == 7 and sum(i["noise"] for i in everything["items"]) == 3

        teams = {i["id"]: i["team"] for i in body["items"]}
        assert sorted(teams.values()) == ["data-eng", "finance", "finance", "growth"]
        fin = (await c.get("/api/v1/incidents", params={"team": "finance"})).json()
        assert {i["fqn"] for i in fin["items"]} == {"iceberg.analytics.orders", "iceberg.analytics.orders_daily"}
        eng = (await c.get("/api/v1/incidents", params={"team": "data-eng"})).json()
        assert [i["kind"] for i in eng["items"]] == ["sla_breach"]
        growth = (await c.get("/api/v1/incidents", params={"team": "growth"})).json()
        assert [i["kind"] for i in growth["items"]] == ["anomaly"]

        both = (await c.get("/api/v1/incidents", params={"kind": "write_failed", "severity": "critical"})).json()
        assert both["total"] == 1

        s = (await c.get("/api/v1/incidents/summary")).json()
        assert s["totals"]["incidents"] == 4 and s["totals"]["noise_hidden"] == 3
        assert {k["kind"]: k["incidents"] for k in s["kind"]} == {"write_failed": 2, "anomaly": 1, "sla_breach": 1}
        by_obj = {o["object"]: o["incidents"] for o in s["object"]}
        assert by_obj["iceberg.analytics.orders"] == 1 and by_obj["(no object)"] == 1
        schema = (await c.get("/api/v1/incidents/summary", params={"object_level": "schema"})).json()
        assert {o["object"]: o["incidents"] for o in schema["object"]}["iceberg.analytics"] == 2
        assert {t["team"] for t in s["team"]} == {"finance", "data-eng", "growth"}
