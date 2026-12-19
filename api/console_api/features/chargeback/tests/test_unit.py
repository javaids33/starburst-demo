"""Unit tests: report math, CSV, attribution (teams GOLDEN contract), router with FakeDb."""

from datetime import UTC, datetime

import pytest

from console_api.features.chargeback.report import IDLE_KEY, build_report, period_bounds, to_csv
from console_api.features.chargeback.store import resolve_events
from console_api.features.chargeback.worker import process_once
from console_api.features.teams.contract import GOLDEN_RESOLUTION
from console_api.features.teams.resolution import resolve, state_from_dict
from console_api.testing import FakeDb, app_client, make_ctx

AGG = [
    {"team": "Finance", "sub": None, "queries": 3, "cpu_s": 30.0, "scan_bytes": 100.0, "cost_usd": 6.0},
    {"team": "Ops", "sub": None, "queries": 1, "cpu_s": 10.0, "scan_bytes": 0.0, "cost_usd": 2.0},
]


def test_period_bounds():
    s, e = period_bounds("2026-12")
    assert s == datetime(2026, 12, 1, tzinfo=UTC) and e == datetime(2027, 1, 1, tzinfo=UTC)
    with pytest.raises(ValueError):
        period_bounds("2026-13")


def test_idle_off_has_own_row_and_totals():
    r = build_report(AGG, cluster=10.0, allocate_idle=False, budgets={"Finance": 12.0})
    assert [x["key"] for x in r["rows"]] == ["Finance", "Ops", IDLE_KEY] or r["rows"][-1]["key"] == IDLE_KEY
    assert r["totals"] == {"allocated": 8.0, "idle": 2.0, "cluster": 10.0}
    assert sum(x["cost_usd"] for x in r["rows"]) == pytest.approx(10.0)
    fin = next(x for x in r["rows"] if x["key"] == "Finance")
    assert fin["budget_used_pct"] == pytest.approx(50.0) and fin["share_pct"] == pytest.approx(60.0)


def test_idle_on_spreads_proportionally():
    r = build_report(AGG, cluster=10.0, allocate_idle=True)
    assert all(x["key"] != IDLE_KEY for x in r["rows"])
    costs = {x["key"]: x["cost_usd"] for x in r["rows"]}
    assert costs["Finance"] == pytest.approx(7.5) and costs["Ops"] == pytest.approx(2.5)
    assert r["totals"]["allocated"] == pytest.approx(10.0) == r["totals"]["cluster"]


def test_cluster_below_allocated_never_negative_idle():
    r = build_report(AGG, cluster=1.0, allocate_idle=False)
    assert r["totals"]["idle"] == 0.0 and all(x["key"] != IDLE_KEY for x in r["rows"])


def test_budget_uses_team_total_for_subgroups():
    agg = [
        {"team": "Finance", "sub": "a", "queries": 1, "cpu_s": 1, "scan_bytes": 0, "cost_usd": 1.0},
        {"team": "Finance", "sub": "b", "queries": 1, "cpu_s": 1, "scan_bytes": 0, "cost_usd": 1.0},
    ]
    r = build_report(agg, cluster=0, allocate_idle=False, budgets={"Finance": 4.0}, group_by="team,user")
    assert {x["key"] for x in r["rows"]} == {"Finance / a", "Finance / b"}
    assert all(x["budget_used_pct"] == pytest.approx(50.0) for x in r["rows"])


def test_csv_header_and_rows():
    r = build_report(AGG, cluster=8.0, allocate_idle=False)
    lines = to_csv(r).strip().splitlines()
    assert lines[0] == "key,queries,cpu_s,scan_bytes,cost_usd,share_pct,budget_used_pct"
    assert len(lines) == 3 and lines[1].startswith("Finance,3,")


class _Teams:
    def __init__(self, state):
        self.state = state_from_dict(state)

    async def resolve_team(self, user, groups=(), client_tags=(), source=None, catalog=None, client_info=None):
        return resolve(self.state, user=user, groups=list(groups), client_tags=list(client_tags), source=source,
                       catalog=catalog, client_info=client_info)  # fmt: skip


@pytest.mark.parametrize("case", GOLDEN_RESOLUTION, ids=lambda c: c["name"])
async def test_attribution_matches_golden(case):
    db = FakeDb()
    ctx = make_ctx(db=db)
    ctx.registry.register("service", "teams", _Teams(case["state"]))
    i = case["input"]
    ev = {
        "query_id": "q", "user_name": i["user"], "groups": i.get("groups", []), "client_tags": i.get("client_tags", []),
        "source": i.get("source"), "catalog": i.get("catalog"), "client_info": i.get("client_info"),
    }  # fmt: skip
    await resolve_events(ctx, [ev])
    assert db.executed[-1][1][:2] == ("q", case["expect"])


async def test_worker_resolves_batch_and_advances_watermark():
    ev = {"query_id": "q1", "user_name": "alice", "client_tags": ["team:finance"], "completed_seq": 5}
    db = FakeDb().when(r"FROM query_events_completed", [ev])
    ctx = make_ctx(db=db)
    ctx.registry.register(
        "service", "teams", _Teams({"teams": ["finance", "Unassigned"], "members": {}, "mappings": []})
    )
    assert await process_once(ctx) == 1
    assert db.calls("INSERT INTO chargeback_query_team")[0][1][:2] == ("q1", "finance")
    assert db.calls("core_watermarks")


_AGG_SQL = r"FROM cost_model_query c"
_PRICING = [{"id": 1, "effective_from": datetime(1970, 1, 1, tzinfo=UTC), "model": "vcpu_hour", "vcpu_hour_usd": 0.04,
             "node_hour_usd": 0.4, "vcpus_per_node": 8, "mem_gb_hour_usd": 0.005, "scan_tb_usd": 5.0,
             "cluster_nodes": 1}]  # fmt: skip


def _db(allocate_idle=False):
    return (
        FakeDb()
        .when(r"FROM cost_model_pricing", _PRICING)
        .when(r"FROM chargeback_settings", [{"allocate_idle": allocate_idle}])
        .when(_AGG_SQL + r".*GROUP BY", AGG)
    )


async def test_report_endpoints():
    async with app_client(["chargeback", "cost_model", "teams"], db=_db()) as c:
        j = (await c.get("/api/v1/chargeback/report?period=2020-01")).json()
        assert j["period"] == "2020-01" and j["totals"]["allocated"] == 8.0
        assert j["totals"]["cluster"] == pytest.approx(0.4 * 744)  # full month for a past period
        assert (await c.get("/api/v1/chargeback/report?period=bad")).status_code == 422
        assert (await c.get("/api/v1/chargeback/report?group_by=nope")).status_code == 422
        r = await c.get("/api/v1/chargeback/report.csv?period=2020-01")
        assert r.headers["content-type"].startswith("text/csv")
        assert r.text.splitlines()[0].startswith("key,queries")
        for p in ("/api/v1/chargeback", "/api/v1/chargeback/"):
            assert (await c.get(p)).status_code == 200


async def test_settings_admin_only():
    async with app_client(["chargeback", "cost_model", "teams"], db=_db(), user="bob", admins="alice") as c:
        assert (await c.put("/api/v1/chargeback/settings", json={"allocate_idle": True})).status_code == 403
        assert (await c.post("/api/v1/chargeback/reresolve")).status_code == 403
        assert (await c.get("/api/v1/chargeback/settings")).json() == {"allocate_idle": False}
    db = _db()
    async with app_client(["chargeback", "cost_model", "teams"], db=db, user="alice", admins="alice") as c:
        assert (await c.put("/api/v1/chargeback/settings", json={"allocate_idle": True})).status_code == 200
    assert db.calls("INSERT INTO chargeback_settings")[0][1] == (True,)


async def test_snapshot_stores_payload():
    db = _db().when(r"INSERT INTO chargeback_snapshots", [{"id": 1, "period": "2020-01"}])
    async with app_client(["chargeback", "cost_model", "teams"], db=db) as c:
        r = await c.post("/api/v1/chargeback/snapshots", json={"period": "2020-01"})
        assert r.status_code == 200
        assert (await c.post("/api/v1/chargeback/snapshots", json={"period": "x"})).status_code == 422
        assert (await c.get("/api/v1/chargeback/snapshots/9")).status_code == 404
    assert '"Finance"' in db.calls("INSERT INTO chargeback_snapshots")[0][1][2]


def test_split_internal_hides_platform_and_accept_teams():
    from console_api.features.chargeback.report import is_internal_team, split_internal

    assert all(is_internal_team(t) for t in ("platform", "acceptance-tests", "accept_s3_team_beta"))
    assert not any(is_internal_team(t) for t in ("Finance", "Unassigned", "platform-eng", None))
    agg = AGG + [
        {"team": "platform", "sub": None, "queries": 40, "cpu_s": 1.0, "scan_bytes": 0.0, "cost_usd": 3.0},
        {"team": "accept_s3_team_beta", "sub": None, "queries": 2, "cpu_s": 1.0, "scan_bytes": 0.0, "cost_usd": 1.0},
    ]
    keep, hidden = split_internal(agg)
    assert [r["team"] for r in keep] == ["Finance", "Ops"]
    assert hidden == {"teams": ["accept_s3_team_beta", "platform"], "cost_usd": 4.0, "queries": 42}
    # idle is unchanged when hidden cost leaves the cluster total too
    full = build_report(agg, cluster=14.0, allocate_idle=False)
    vis = build_report(keep, cluster=14.0 - hidden["cost_usd"], allocate_idle=False)
    assert full["totals"]["idle"] == pytest.approx(vis["totals"]["idle"])
