"""S9.platform_metrics: one operations dashboard (query plane, capacity plane, governance, cross-plane).

Needs the rebuilt api (platform_metrics feature) with the shared-catalog seed run (which backfills the simulated 30-day
capacity history; the test calls the admin backfill itself when no seeded hours exist). The hourly rollups are built by a
worker; every test that reads fresh events first calls POST /refresh (admin) and waits for the rollup to show them.
Events posted here use their own users and a unique source, so exact numbers can be asserted next to the seeded traffic.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from console_api.testing.events import make_trino_event
from tests_acceptance.conftest import psql

pytestmark = pytest.mark.acceptance
P = "/api/v1/platform_metrics"
SOURCE = "accept-s9-pm"
FAST_S = 3.0  # a plane must load from rollups, not from scans of query_events


@pytest.fixture(scope="module", autouse=True)
def rolled_up(api_module):
    """Roll pending events up once, and seed the simulated capacity history when the shared-catalog seed did not."""
    api_module.json_ok("POST", f"{P}/refresh")
    if api_module.json_ok("GET", f"{P}/status")["capacity"]["seeded_hours"] == 0:
        api_module.json_ok("POST", f"{P}/capacity/backfill", json={"days": 30, "seed": 7})


def plane(api, name: str, **params) -> dict:
    t0 = time.perf_counter()
    out = api.json_ok("GET", f"{P}/{name}", params=params or None)
    assert time.perf_counter() - t0 < FAST_S * 4, f"{name} took {time.perf_counter() - t0:.1f}s"
    assert all("error" not in m for m in out["metrics"].values()), {k: m["error"] for k, m in out["metrics"].items() if "error" in m}
    return out


def post_query(api, *, user: str, sql: str, ua: str = "Trino JDBC Driver/468", minutes_ago: float = 5.0, wall: float = 2.0, state_error=None,
               tables=(("iceberg", "accept_s9_pm", "orders"),), output=None, **stats):
    qid = f"{(datetime.now(UTC) - timedelta(minutes=minutes_ago)):%Y%m%d_%H%M%S}_{uuid.uuid4().int % 100000:05d}_{uuid.uuid4().hex[:5]}"
    end = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    inputs = [(".".join(t), ["id"], 1) for t in tables]
    kw = dict(query_id=qid, sql=sql, user=user, source=SOURCE, wall_s=wall, end_time=end, catalog="iceberg", schema="accept_s9_pm",
              cpu_s=wall * 0.5, failure=state_error, inputs=inputs if not state_error else (), tables=[i[0] for i in inputs], **stats)
    if output:
        kw["output"] = output
    created = make_trino_event(kind="created", **{k: v for k, v in kw.items() if k not in ("cpu_s", "failure", "inputs")})
    done = make_trino_event(kind="completed", **kw)
    for body in (created, done):
        body["context"]["userAgent"] = ua
    api.json_ok("POST", "/api/v1/events/trino", json=created)
    api.json_ok("POST", "/api/v1/events/trino", json=done)
    return qid, end


def test_every_metric_has_a_definition_and_a_data_source(api, evidence):
    ev = evidence("S2.4")
    cat = api.json_ok("GET", f"{P}/catalog")
    ev.data("metrics", len(cat["metrics"]))
    assert {t["id"] for t in cat["tabs"]} == {"query", "capacity", "governance", "cross"}
    assert len(cat["metrics"]) == 25
    for m in cat["metrics"]:
        assert m["definition"].endswith(".") and len(m["source"]) > 8, m["id"]
    for tab, name in (("query", "query-plane"), ("capacity", "capacity"), ("governance", "governance"), ("cross", "cross-plane")):
        served = plane(api, name, days=7)["metrics"]
        assert set(served) == {m["id"] for m in cat["metrics"] if m["tab"] == tab}
        assert all(v["definition"] and v["source"] for v in served.values())


def test_query_plane_numbers_for_a_known_workload(api, wait_until, evidence):
    ev = evidence("S2.4", "S3.6")
    marker = f"pm_{uuid.uuid4().hex[:8]}"
    ana, bo = f"{marker}_ana", f"{marker}_bo"
    sql = f"SELECT count(*) AS {marker} FROM iceberg.accept_s9_pm.orders WHERE region = 'x'"
    for i in range(12):  # one fingerprint, two users: a cache candidate
        post_query(api, user=ana if i % 2 else bo, sql=sql, minutes_ago=10 + i, wall=4.0, physicalInputBytes=100_000, physicalInputRows=1000, outputRows=2,
                   queuedTime=1.5)
    post_query(api, user=ana, sql=f"SELECT {marker} FROM iceberg.accept_s9_pm.missing", state_error=("TABLE_NOT_FOUND", "USER_ERROR", "Table does not exist"),
               ua="Trino Python Client/0.341.0", minutes_ago=3)
    post_query(api, user=ana, sql=f"INSERT INTO iceberg.accept_s9_pm.out SELECT 1 /* {marker} */", minutes_ago=2,
               output=("iceberg.accept_s9_pm.out", [("id", [("iceberg.accept_s9_pm.orders", "id")])]), writtenBytes=4096, writtenRows=64, query_type="INSERT")

    def rolled():
        api.json_ok("POST", f"{P}/refresh")
        rows = {r["key"]: r for r in plane(api, "query-plane", days=1, dim="user")["metrics"]["cost_by_dim"]["rows"]}
        # ingest is asynchronous (202 before the row is stored): wait for all 8 + 6 queries, not just both users
        ok = {ana, bo} <= set(rows) and rows[ana]["queries"] >= 8 and rows[bo]["queries"] >= 6
        return rows if ok else None

    rows = wait_until(rolled, timeout=90, interval=3, desc="the rollup to show the posted queries")
    assert rows[ana]["queries"] == 6 + 2 and rows[bo]["queries"] == 6, (rows[ana], rows[bo])
    assert abs(rows[bo]["cpu_s"] - 6 * 2.0) < 1e-6
    q = plane(api, "query-plane", days=1, dim="user")["metrics"]
    # repeated query: 12 runs of one fingerprint by two users, ranked as a candidate
    rep = next(r for r in q["repeated_queries"]["rows"] if marker in r["sample_sql"])
    assert rep["runs"] == 12 and rep["n_users"] == 2 and rep["recommendation"] == "result cache"
    assert rep["saved_cpu_s"] == pytest.approx(24.0 * 11 / 12, rel=0.01) and rep["avg_cpu_s"] == pytest.approx(2.0)
    # scan efficiency: 100000 bytes scanned for 2 rows returned, per query
    eff = {r["key"]: r for r in q["scan_efficiency"]["by_user"]}
    ev.data("scan", eff.get(bo))
    assert eff[bo]["bytes_per_row_returned"] == pytest.approx(50_000.0, rel=0.01)
    # client adoption: the unique source is a tool of its own; the driver version is read from the user agent
    tools = {t["tool"]: t for t in q["client_adoption"]["tools"]}
    assert tools[SOURCE]["users"] >= 2 and tools[SOURCE]["queries"] >= 14
    drivers = {(d["driver"], d["version"]): d for d in q["client_adoption"]["drivers"]}
    assert drivers[("trino-jdbc", "468")]["queries"] >= 13 and drivers[("trino-python-client", "0.341")]["queries"] >= 1
    # failures and the top error, queue wait percentiles, write footprint
    fr = q["failure_rate"]
    assert any(e["error_code"] == "TABLE_NOT_FOUND" for e in fr["top_errors"]) and fr["totals"]["failed"] >= 1
    qw = q["queue_wait"]["overall"]
    assert qw["n"] >= 14 and qw["p50"] is not None and qw["p50"] <= qw["p95"] <= qw["p99"]
    # by_table is the top 20 by bytes, where a 4 KB test write need not rank on a busy estate: check the rollup row
    wf = q["write_footprint"]
    assert wf["total_written_bytes"] >= 4096
    out = "iceberg.accept_s9_pm.out"
    assert any(t["fqn"] == out for t in wf["by_table"]) or int(
        psql(f"SELECT coalesce(sum(written_bytes), 0) FROM platform_metrics_tables WHERE fqn = '{out}'").strip() or 0) >= 4096
    ev.step("exact per-user counts and cpu, repeated-fingerprint candidate, driver versions, error code, queue p99, write footprint")


def test_cost_can_be_grouped_by_team_and_group(api, evidence):
    ev = evidence("S2.4")
    for dim in ("team", "group"):
        rows = plane(api, "query-plane", days=30, dim=dim)["metrics"]["cost_by_dim"]
        ev.data(dim, rows["rows"][:3])
        assert rows["dim"] == dim, dim
        # Trino groups come from a group provider; without one no event carries groups and the group view is empty
        has_groups = dim != "group" or psql("SELECT count(*) FROM query_events WHERE groups <> '{}'").strip() != "0"
        assert rows["rows"] or not has_groups, dim
    teams = plane(api, "query-plane", days=30, dim="team")["metrics"]["cost_by_dim"]["rows"]
    assert len(teams) >= 3 and sum(r["cpu_share"] for r in teams) <= 1.0001 and all(r["members"] >= 1 for r in teams)
    assert api.get(f"{P}/query-plane", params={"dim": "nonsense"}).status_code == 422


def test_catalog_scale_metrics_heat_views_and_client_mix(api, evidence):
    ev = evidence("S3.6", "S2.4")
    q = plane(api, "query-plane", days=30)["metrics"]
    heat = q["table_heat"]
    if heat.get("available"):
        ev.data("heat", {"total": heat["total"], "counts": heat["counts"], "dead_bytes": heat["dead_bytes"]})
        assert heat["total"] >= 1000 and set(heat["counts"]) >= {"hot", "dormant"} and heat["dead"]
    v = q["view_usage"]
    assert v["available"] and v["total_views"] >= 100 and v["views"][0]["reads"] > 0 and v["views"][0]["base_tables"]
    assert v["base_tables"][0]["reads_via_views"] >= v["views"][0]["reads"] or v["base_tables"][0]["views"] >= 1
    tools = {t["tool"] for t in q["client_adoption"]["tools"]}
    assert {"tableau", "superset", "jupyter"} <= tools, tools
    assert q["scan_efficiency"]["by_user"] and q["cost_by_dim"]["rows"][0]["cpu_s"] > 0
    assert q["memory_pressure"]["heap_bytes"] and "spill_events" in q["memory_pressure"]


def test_capacity_history_is_seeded_flagged_and_never_presented_as_live(api, evidence):
    ev = evidence("S2.4")
    st = api.json_ok("GET", f"{P}/status")["capacity"]
    ev.data("status", st)
    assert st["seeded_hours"] >= 600
    out = plane(api, "capacity", days=30)
    m = out["metrics"]
    cpu = m["cpu_utilisation"]
    assert cpu["seeded"] and cpu["seeded_hours"] >= 600 and cpu["note"] and "simulated" in cpu["note"]
    assert any(p["simulated"] for p in cpu["series"]) and all(isinstance(p["simulated"], bool) for p in cpu["series"])
    # the real sampler's hours are live and not marked simulated
    if st["live_hours"]:
        assert any(p["simulated"] is False for p in plane(api, "capacity", days=0.5)["metrics"]["cpu_utilisation"]["series"])
    lag = m["autoscale_lag"]
    ev.data("autoscale", lag["episodes"])
    assert lag["episode_count"] >= 2 and all(e["simulated"] and e["lag_hours"] is not None and e["lag_hours"] >= 2 and e["scaled"] for e in lag["episodes"][:2])
    churn = m["node_churn"]
    assert churn["joins"] >= 6 and churn["leaves"] >= 5 and any(e["leaves"] and e["simulated"] for e in churn["events"]) and churn["seeded"]
    heat = m["concurrency_heatmap"]
    assert len(heat["matrix"]) == 7 and all(len(r) == 24 for r in heat["matrix"]) and heat["peak"]["running"] > 5
    rg = {g["rg"]: g for g in m["rg_saturation"]["groups"]}
    assert rg["adhoc"]["hard_concurrency_limit"] == 10 and rg["workflows"]["hard_concurrency_limit"] == 4
    assert max(g["peak_saturation"] for g in rg.values() if g["peak_saturation"] is not None) <= 1.0
    assert m["heap_headroom"]["series"] and m["heap_headroom"]["min_headroom_pct"] is not None
    for mid in ("cpu_utilisation", "node_churn", "autoscale_lag", "rg_saturation", "concurrency_heatmap", "heap_headroom"):
        assert m[mid]["seeded"], mid


def test_backfill_is_admin_only_idempotent_and_leaves_live_hours_alone(api, evidence):
    ev = evidence("S2.4")
    before = api.json_ok("GET", f"{P}/status")["capacity"]
    assert api.post(f"{P}/capacity/backfill", user="ana.lyst", json={"days": 30}).status_code == 403
    assert api.delete(f"{P}/capacity/backfill", user="ana.lyst").status_code == 403
    r = api.json_ok("POST", f"{P}/capacity/backfill", json={"days": 30, "seed": 7})
    after = api.json_ok("GET", f"{P}/status")["capacity"]
    ev.data("before_after", [before, after])
    assert r["simulated"] and r["hours"] == 720 and len(r["episodes"]) == 4
    assert after["live_hours"] >= before["live_hours"], "a backfill must not turn live hours into simulated ones"
    assert after["seeded_hours"] <= 720 and after["hours"] <= before["hours"] + 2
    assert api.json_ok("GET", f"{P}/capacity", params={"days": 30})["history"]["seeded_hours"] == after["seeded_hours"]


def test_grant_and_member_changes_land_in_the_audit_trail(api, evidence):
    ev = evidence("S2.4")
    team = f"pm-audit-{uuid.uuid4().hex[:6]}"
    api.json_ok("POST", f"{P}/refresh")  # make sure the baseline snapshot exists before the change
    try:
        api.json_ok("POST", "/api/v1/workflow_rbac/grants", json={"team": team, "catalog": "iceberg", "schema_name": "accept_s9_pm", "allow_write": False})
        api.json_ok("POST", f"{P}/refresh")
        api.json_ok("DELETE", f"/api/v1/workflow_rbac/grants/{team}/iceberg/accept_s9_pm")
        api.json_ok("POST", f"{P}/refresh")
        recent = api.json_ok("GET", f"{P}/governance", params={"days": 1})["metrics"]["grant_churn"]["recent"]
        mine = [(r["action"], r["kind"]) for r in recent if team in r["subject"] and not r["simulated"]]
        ev.data("recorded", mine)
        assert ("add", "grant") in mine and ("remove", "grant") in mine, recent[:6]
    finally:
        api.delete(f"/api/v1/workflow_rbac/grants/{team}/iceberg/accept_s9_pm")
    ch = api.json_ok("GET", f"{P}/governance", params={"days": 30})["metrics"]["grant_churn"]
    assert ch["current"]["grants"] >= 1 and ch["seeded"] and any(r["simulated"] for r in ch["recent"]) and ch["total_changes"] >= 2


def test_api_403s_are_counted_and_denied_then_retried_users_are_found(api, wait_until, evidence):
    ev = evidence("S2.4")
    base = api.json_ok("GET", f"{P}/governance", params={"days": 1})["metrics"]["access_denied"]["totals"]
    assert api.post(f"{P}/refresh", user="ana.lyst").status_code == 403  # a non-admin is refused: a counted API 403
    marker = uuid.uuid4().hex[:8]
    dee, fay = f"pm_dee_{marker}", f"pm_fay_{marker}"
    denied_sql = f"SELECT * FROM iceberg.accept_s9_pm.secret /* {marker} */"
    err = ("PERMISSION_DENIED", "USER_ERROR", "Access Denied: Cannot select from table iceberg.accept_s9_pm.secret")
    secret = (("iceberg", "accept_s9_pm", "secret"),)
    post_query(api, user=dee, sql=denied_sql, state_error=err, tables=secret, minutes_ago=20)
    post_query(api, user=dee, sql=denied_sql, tables=secret, minutes_ago=14)  # retried six minutes later, after a grant: succeeded
    post_query(api, user=fay, sql=denied_sql + " /* fay */", state_error=err, tables=secret, minutes_ago=20)  # never retried

    def found():
        api.json_ok("POST", f"{P}/refresh")
        rows = plane(api, "cross-plane", days=1, retry_minutes=30)["metrics"]["denied_retries"]["rows"]
        mine = {r["user"]: r for r in rows if r["user"] in (dee, fay)}
        return mine if len(mine) == 2 else None

    mine = wait_until(found, timeout=90, interval=3, desc="denied queries in the rollup")
    ev.data("rows", mine)
    assert mine[dee]["retried"] and mine[dee]["succeeded"] is True and 300 <= mine[dee]["retry_after_s"] <= 420 and mine[dee]["tables"] == ["iceberg.accept_s9_pm.secret"]
    assert mine[fay]["retried"] is False and mine[fay]["succeeded"] is None
    short = plane(api, "cross-plane", days=1, retry_minutes=2)["metrics"]["denied_retries"]
    assert next(r for r in short["rows"] if r["user"] == dee)["retried"] is False, "a 2-minute window must not see a retry that came 6 minutes later"
    d = plane(api, "governance", days=1)["metrics"]["access_denied"]
    assert d["totals"]["denied_queries"] >= base["denied_queries"] + 2 and any(u["user"] == dee for u in d["top_users"])
    assert d["totals"]["api_403"] >= base["api_403"] + 1, (base, d["totals"])
    assert any(t["table"] == "iceberg.accept_s9_pm.secret" for t in d["top_tables"])


def test_governance_platform_and_cross_plane_metrics_on_the_demo_estate(api, evidence):
    ev = evidence("S2.4")
    g = plane(api, "governance", days=30)["metrics"]
    jobs = g["job_reliability"]
    ev.data("jobs", jobs["jobs"]["totals"])
    assert jobs["jobs"]["totals"]["runs"] > 0 and 0 < jobs["jobs"]["totals"]["success_rate"] <= 1 and jobs["recovery"]["failures"] >= jobs["recovery"]["recovered"]
    pj = g["platform_jobs"]
    assert pj["internal_total"] > 0 and pj["inventory"]["objects"] > 1000 and pj["retention"]["events"] > 0
    assert g["worksheet_usage"]["totals"]["editor_runs"] >= 0 and g["grant_churn"]["current"]["mappings"] >= 1
    x = plane(api, "cross-plane", days=30)["metrics"]
    ov = x["queue_vs_load"]
    assert ov["seeded"] and ov["hours_with_cluster_load"] >= 600 and ov["series"] and {"cpu_pct", "queue_p95_s", "failed"} <= set(ov["series"][-1])
    assert any(p["simulated"] for p in ov["series"]) and ov["note"]
    cost = x["cost_by_rg_hour"]
    assert cost["total_usd"] >= 0 and cost["groups"] is not None


def test_planes_load_from_rollups_quickly(api, evidence):
    ev = evidence("S2.4")
    timings = {}
    for name in ("query-plane", "capacity", "governance", "cross-plane"):
        api.json_ok("GET", f"{P}/{name}", params={"days": 30})  # warm connection
        t0 = time.perf_counter()
        api.json_ok("GET", f"{P}/{name}", params={"days": 30})
        timings[name] = round(time.perf_counter() - t0, 2)
    ev.data("seconds", timings)
    assert all(v < FAST_S + 4 for v in timings.values()), timings  # table_heat builds 1000+ rows; the rest read rollups
    assert max(v for k, v in timings.items() if k != "query-plane") < FAST_S, timings
