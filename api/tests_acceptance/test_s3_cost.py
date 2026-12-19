"""Wishlist section 3, cost half, on the live stack.

S3.3 cost by query and by compute (+ cost alerts)   cost_model, cost_alerts
S3.4 chargeback by team or group                    teams, chargeback, cost_alerts (budget rule)
Users, teams and rules are prefixed accept_s3_; per-run suffixes let counts be asserted exactly.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_s3_support import ensure_mapping, ensure_team, heavy_sql, uid

LIGHT = "SELECT count(*) FROM tpch.tiny.nation WHERE nationkey >= {}"


def _cost(api, qid):
    r = api.get(f"/api/v1/cost_model/queries/{qid}")
    return r.json() if r.status_code == 200 else None


# ------------------------------------------------------------------------------------------------ S3.3
def test_cost_by_query_user_job_and_compute(api, trino, wait_until, evidence):
    ev = evidence("S3.3")
    r = uid()
    big, small = f"accept_s3_costbig_{r}", f"accept_s3_costsmall_{r}"
    job_src, adhoc_src = f"accept-s3-job-{r}", f"accept-s3-adhoc-{r}"
    alias = f"c_{r}"

    ev.step(f"{big} runs one heavy lineitem scan as job source {job_src}; {small} runs 3 light lookups")
    heavy = trino(heavy_sql(alias, 10), user=big, source=job_src)["query_id"]
    lights = [trino(LIGHT.format(i), user=small, source=adhoc_src)["query_id"] for i in range(3)]
    def stored():
        got = {t["query_id"] for u in (big, small) for t in api.json_ok(
            "GET", "/api/v1/cost_model/queries/top", params={"by": "cost", "since": "1h", "user": u})["items"]}
        return got if {heavy, *lights} <= got else None

    wait_until(stored, timeout=120, interval=3, desc="cost worker (30s) to store the 4 query costs")

    pricing = api.json_ok("GET", "/api/v1/cost_model/pricing")["current"]
    # other sections run on the same stack, so rank within this test's two users (the whole-cluster list is checked below)
    top = [t for u in (big, small) for t in api.json_ok(
        "GET", "/api/v1/cost_model/queries/top", params={"by": "cost", "since": "1h", "user": u})["items"]]
    top.sort(key=lambda t: -t["cost_total_usd"])
    ids = [t["query_id"] for t in top]
    assert heavy in ids and all(q in ids for q in lights)
    row = top[ids.index(heavy)]
    ev.data("heavy_row", row)
    # which queries drive spend: the heavy one ranks above every light one
    assert all(ids.index(heavy) < ids.index(q) for q in lights)
    assert row["cost_total_usd"] > max(top[ids.index(q)]["cost_total_usd"] for q in lights)
    assert row["user_name"] == big and row["source"] == job_src and "lineitem" in row["sql"].lower()
    # the number follows the published pricing model
    assert pricing["model"] == "vcpu_hour"
    exp_cpu = row["cpu_s"] / 3600 * pricing["vcpu_hour_usd"]
    assert row["cost_cpu_usd"] == pytest.approx(exp_cpu, rel=1e-6)
    assert row["cost_total_usd"] == pytest.approx(row["cost_cpu_usd"] + row["cost_mem_usd"] + row["cost_scan_usd"], rel=1e-9)
    assert row["cost_total_usd"] > 0
    one = api.json_ok("GET", f"/api/v1/cost_model/queries/{heavy}")
    assert one["cost_total_usd"] == pytest.approx(row["cost_total_usd"], rel=1e-9)
    cluster_top = api.json_ok("GET", "/api/v1/cost_model/queries/top", params={"by": "cost", "since": "1h", "limit": 5})["items"]
    assert cluster_top == sorted(cluster_top, key=lambda t: -t["cost_total_usd"]) and len(cluster_top) == 5
    ev.step(f"heavy query ${row['cost_total_usd']:.8f} (cpu {row['cpu_s']:.2f}s) vs light max "
            f"${max(top[ids.index(q)]['cost_total_usd'] for q in lights):.8f}")

    # which users, jobs and compute drive spend
    def summary(group_by):
        return api.json_ok("GET", "/api/v1/cost_model/summary", params={"since": "1h", "group_by": group_by})

    s_user = {x["key"]: x for x in summary("user")["rows"]}
    assert s_user[big]["queries"] == 1 and s_user[small]["queries"] == 3
    assert s_user[big]["cost_total_usd"] > s_user[small]["cost_total_usd"] > 0
    s_src = {x["key"]: x for x in summary("source")["rows"]}
    assert s_src[job_src]["queries"] == 1 and s_src[job_src]["cost_total_usd"] > s_src[adhoc_src]["cost_total_usd"]
    s_cat = {x["key"]: x for x in summary("catalog")["rows"]}
    assert "tpch" in s_cat and s_cat["tpch"]["queries"] >= 4, "compute dimension: catalog"
    s_rg = summary("resource_group")["rows"]
    assert s_rg and sum(x["queries"] for x in s_rg) >= 4, "compute dimension: resource group"
    s_fp = summary("fingerprint")["rows"]
    assert any(x["queries"] == 1 and x["cost_total_usd"] == pytest.approx(row["cost_total_usd"], rel=1e-9) for x in s_fp), "per-job fingerprint"
    s_wl = {x["key"] for x in summary("workload_type")["rows"]}
    assert s_wl, s_wl
    # allocation model: allocated + explicit unallocated capacity == cluster cost
    s = summary("user")
    assert s["allocated"] == pytest.approx(sum(x["cost_total_usd"] for x in s["rows"]), rel=1e-9)
    assert s["unallocated"] >= 0 and s["cluster_cost"] > 0
    assert s["unallocated"] + s["allocated"] == pytest.approx(max(s["cluster_cost"], s["allocated"]), rel=1e-9)
    internal = api.json_ok("GET", "/api/v1/cost_model/internal", params={"since": "1h"})
    assert internal["queries"] >= 0 and "cost_total_usd" in internal
    ev.step(f"allocated ${s['allocated']:.6f} + unallocated ${s['unallocated']:.4f} = cluster ${s['cluster_cost']:.4f}; "
            f"console-internal spend kept separate (${internal['cost_total_usd']:.6f})")

    # cost alerts: an expensive-query rule fires on exactly this query, a budget rule on the user
    rules = []
    try:
        thr = row["cost_total_usd"] / 2
        r1 = api.json_ok("POST", "/api/v1/cost_alerts/rules", json={"scope": "user", "scope_value": big, "kind": "query_cost", "threshold": thr})
        r2 = api.json_ok("POST", "/api/v1/cost_alerts/rules", json={"scope": "user", "scope_value": small, "kind": "query_cost", "threshold": thr})
        rules = [r1, r2]
        res = api.json_ok("POST", "/api/v1/cost_alerts/evaluate")
        assert res["rules"] >= 2
        a1 = api.json_ok("GET", "/api/v1/cost_alerts/alerts", params={"rule_id": r1["id"]})["items"]
        a2 = api.json_ok("GET", "/api/v1/cost_alerts/alerts", params={"rule_id": r2["id"]})["items"]
        ev.data("alerts", {"expensive": a1, "light": a2})
        assert len(a1) == 1 and a1[0]["scope_value"] == big and a1[0]["observed"] == pytest.approx(row["cost_total_usd"], rel=1e-9)
        assert a2 == [], "light user stays under the threshold"
        api.json_ok("POST", "/api/v1/cost_alerts/evaluate")
        assert len(api.json_ok("GET", "/api/v1/cost_alerts/alerts", params={"rule_id": r1["id"]})["items"]) == 1, "idempotent"
        inc = [i for i in api.json_ok("GET", "/api/v1/incidents", params={"kind": "cost"})["items"]
               if f"cost:{r1['id']}:" in str(i.get("dedup_key"))]
        assert inc, "alert opens a cost incident"
        for i in inc:
            api.post(f"/api/v1/incidents/{i['id']}/resolve", json={"resolution": "acceptance cleanup"})
        ev.step(f"query_cost rule fired once for {big} (observed ${a1[0]['observed']:.8f}), not for {small}; incident opened")
    finally:
        for rule in rules:
            api.delete(f"/api/v1/cost_alerts/rules/{rule['id']}")


# ------------------------------------------------------------------------------------------------ S3.4
def test_chargeback_by_team(api, trino, wait_until, evidence):
    ev = evidence("S3.4")
    r = uid()
    ta, tb = "accept_s3_team_alpha", "accept_s3_team_beta"
    ua, ub, uc, ud = (f"accept_s3_cb_{n}_{r}" for n in "abcd")
    alias = f"c_{r}"
    team_a = ensure_team(api, ta, budget=0.00001)
    ensure_team(api, tb, budget=None)
    ensure_mapping(api, ta, "user_regex", "^accept_s3_cb_[ab]_")
    ev.step(f"teams {ta} (budget $0.00001) and {tb}; mapping user_regex ^accept_s3_cb_[ab]_ -> {ta}; "
            f"{tb} reached by client tag team:{tb}; one user mapped to nothing")

    assert api.json_ok("GET", "/api/v1/teams/resolve", params={"user": ua})["team"] == ta
    assert api.json_ok("GET", "/api/v1/teams/resolve", params={"user": ud, "tags": f"team:{tb}"})["team"] == tb
    assert api.json_ok("GET", "/api/v1/teams/resolve", params={"user": uc})["team"] == "Unassigned"

    def report(group_by="team", **kw):
        return {x["key"]: x for x in api.json_ok("GET", "/api/v1/chargeback/report", params={"group_by": group_by, **kw})["rows"]}

    b = report()
    b_a, b_b = (b.get(k, {}).get("queries", 0) for k in (ta, tb))
    ids = {}
    ids["a"] = [trino(heavy_sql(alias, 8), user=ua)["query_id"], trino(LIGHT.format(1), user=ub)["query_id"]]
    ids["b"] = [trino(heavy_sql(alias, 8), user=ud, client_tags=[f"team:{tb}"])["query_id"]]
    ids["u"] = [trino(LIGHT.format(2), user=uc)["query_id"]]

    def landed():
        rep = report()
        got = (rep.get(ta, {}).get("queries", 0) - b_a, rep.get(tb, {}).get("queries", 0) - b_b)
        # Unassigned is shared with every other user of the stack: look at this test's unmapped user only
        return rep if got == (2, 1) and report("team,user").get(f"Unassigned / {uc}", {}).get("queries") == 1 else None

    rep = wait_until(landed, timeout=150, interval=5, desc="cost worker (30s) + chargeback resolver (30s) to attribute the queries")
    full = api.json_ok("GET", "/api/v1/chargeback/report")
    ev.data("report", full)
    # spend by team
    assert rep[ta]["cost_usd"] > 0 and rep[tb]["cost_usd"] > 0 and rep["Unassigned"]["cost_usd"] > 0
    assert rep[ta]["cpu_s"] > 0 and abs(sum(x["share_pct"] for x in rep.values()) - 100) < 1e-6
    # explicit unallocated capacity, never silently dropped
    assert "Unallocated capacity" in rep and rep["Unallocated capacity"]["cost_usd"] > 0
    assert full["totals"]["cluster"] == pytest.approx(
        sum(x["cost_usd"] for x in full["rows"] if x["key"] != "Unallocated capacity") + rep["Unallocated capacity"]["cost_usd"], rel=1e-6)
    # budget use
    assert rep[ta]["budget_used_pct"] is not None and rep[ta]["budget_used_pct"] > 100, rep[ta]
    # idle can be spread over teams instead
    spread = api.json_ok("GET", "/api/v1/chargeback/report", params={"allocate_idle": "true"})
    keys = {x["key"] for x in spread["rows"]}
    assert "Unallocated capacity" not in keys and spread["totals"]["allocated"] >= full["totals"]["allocated"]
    assert sum(x["cost_usd"] for x in spread["rows"]) == pytest.approx(spread["totals"]["allocated"], rel=1e-6)
    ev.step(f"report: {ta} ${rep[ta]['cost_usd']:.8f} ({rep[ta]['budget_used_pct']:.0f}% of budget), {tb} "
            f"${rep[tb]['cost_usd']:.8f}, Unassigned ${rep['Unassigned']['cost_usd']:.8f}, "
            f"unallocated ${rep['Unallocated capacity']['cost_usd']:.2f}")

    # drill down: which users / workload types / catalogs inside a team
    users = report("team,user")
    assert users[f"{ta} / {ua}"]["queries"] == 1 and users[f"{ta} / {ub}"]["queries"] == 1
    assert users[f"{ta} / {ua}"]["cost_usd"] > users[f"{ta} / {ub}"]["cost_usd"], "heavy user costs more than light user"
    assert f"{tb} / {ud}" in users
    wl = report("team,workload_type")
    assert any(k.startswith(f"{ta} / ") for k in wl)
    cat = report("team,catalog")
    assert f"{ta} / tpch" in cat
    drill = api.json_ok("GET", f"/api/v1/chargeback/teams/{ta}/drill")
    assert {x["key"] for x in drill["by_user"]} >= {ua, ub} and drill["budget"] == pytest.approx(0.00001)
    assert drill["budget_used_pct"] > 100 and drill["top_queries"] and drill["daily"]
    assert drill["top_queries"][0]["cost_total_usd"] >= drill["top_queries"][-1]["cost_total_usd"]

    # exports and immutable monthly statements
    csv = api.get("/api/v1/chargeback/report.csv")
    assert csv.status_code == 200 and "text/csv" in csv.headers["content-type"]
    lines = csv.text.splitlines()
    assert lines[0].startswith("key,queries,cpu_s,scan_bytes,cost_usd,share_pct,budget_used_pct")
    assert any(ln.startswith(ta + ",") for ln in lines) and any(ln.startswith("Unallocated capacity,") for ln in lines)
    snap = api.json_ok("POST", "/api/v1/chargeback/snapshots", json={})
    got = api.json_ok("GET", f"/api/v1/chargeback/snapshots/{snap['id']}")
    assert {x["key"] for x in got["payload"]["rows"]} >= {ta, tb, "Unassigned"} and got["payload"]["budgets"][ta] == pytest.approx(0.00001)
    ev.step(f"drill-down, CSV and snapshot #{snap['id']} ({snap['period']}) consistent with the report")

    # budget alert follows the team
    rule = api.json_ok("POST", "/api/v1/cost_alerts/rules", json={"scope": "team", "scope_value": ta, "kind": "monthly_budget_pct", "threshold": 100})
    try:
        api.json_ok("POST", "/api/v1/cost_alerts/evaluate")
        al = api.json_ok("GET", "/api/v1/cost_alerts/alerts", params={"rule_id": rule["id"]})["items"]
        assert len(al) == 1 and al[0]["scope_value"] == ta and al[0]["observed"] > 100
        for i in api.json_ok("GET", "/api/v1/incidents", params={"kind": "cost"})["items"]:
            if f"cost:{rule['id']}:" in str(i.get("dedup_key")):
                assert i["severity"] == "critical"
                api.post(f"/api/v1/incidents/{i['id']}/resolve", json={"resolution": "acceptance cleanup"})
        ev.step(f"monthly_budget_pct rule: alert for {ta} at {al[0]['observed']:.0f}% of budget")
    finally:
        api.delete(f"/api/v1/cost_alerts/rules/{rule['id']}")
    assert team_a["name"] == ta
