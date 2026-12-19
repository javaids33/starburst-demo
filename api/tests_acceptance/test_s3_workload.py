"""Wishlist section 3, workload half, on the live stack.

S3.1 per-user workload profile        user_profile (+ query_history for the same user's queries)
S3.2 anomaly detection with cause     anomalies (real Trino runs for slower; synthetic Trino events for the causes)
S3.5 workload type breakdown + impact workload_classifier + workload_impact
S3.6 usage analytics for published data  usage
Objects are prefixed accept_s3_; users/aliases/tables carry a per-run suffix so counts can be asserted exactly.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_s3_support import SCHEMA, heavy_sql, uid

from console_api.testing.events import make_trino_event


# ------------------------------------------------------------------------------------------------ S3.1
def test_per_user_workload_profile(api, trino, wait_until, evidence):
    ev = evidence("S3.1")
    u = f"accept_s3_prof_{uid()}"
    other = f"accept_s3_other_{uid()}"
    nb, bi = "accept-s3-notebook", "accept-s3-bi"

    ev.step(f"user {u}: 5x nation lookups (notebook), 2x region counts (bi), 1 failing query (notebook)")
    a_ids = [trino(f"SELECT name FROM tpch.tiny.nation WHERE nationkey = {i}", user=u, source=nb)["query_id"]
             for i in range(5)]
    for i in range(2):
        trino(f"SELECT count(*) FROM tpch.tiny.region WHERE regionkey > {i}", user=u, source=bi)
    bad = trino("SELECT no_such_col FROM tpch.tiny.nation", user=u, source=nb, check=False)
    assert bad["error"], bad

    wait_until(lambda: api.json_ok("GET", f"/api/v1/user_profile/users/{u}/queries", user=u)["total"] >= 8,
               timeout=60, interval=2, desc="the 8 query events to land")

    def ready():
        p = api.get(f"/api/v1/user_profile/users/{u}/profile", user=u)
        if p.status_code != 200:
            return None
        p = p.json()
        mix = p.get("workload_mix") or []
        return p if p["totals"]["queries"] == 8 and p.get("cost_usd") is not None and sum(m["queries"] for m in mix) == 8 else None

    p = wait_until(ready, timeout=200, interval=10, desc="profile with cost and workload mix (60s cache + 30s cost worker)")
    ev.data("profile", {k: p[k] for k in ("totals", "sources", "top_fingerprints", "top_tables", "top_errors",
                                          "cost_usd", "workload_mix")})
    t = p["totals"]
    assert t["queries"] == 8 and t["failed"] == 1 and abs(t["failure_rate"] - 1 / 8) < 1e-9
    assert t["wall_s"] > 0 and t["last_seen"]
    # what they run
    fps = p["top_fingerprints"]
    assert fps[0]["count"] == 5 and "nation" in fps[0]["sample_sql"].lower(), fps
    assert any(f["count"] == 2 and "region" in f["sample_sql"].lower() for f in fps), fps
    tables = {x["fqn"]: x["queries"] for x in p["top_tables"]}
    assert tables.get("tpch.tiny.nation", 0) >= 5 and tables.get("tpch.tiny.region") == 2, tables
    srcs = {s["source"]: s["queries"] for s in p["sources"]}
    assert srcs == {nb: 6, bi: 2}, srcs
    assert [e for e in p["top_errors"] if e["error_code"] == "COLUMN_NOT_FOUND" and e["count"] == 1], p["top_errors"]
    # when / how often
    assert sum(sum(row) for row in p["heatmap"]) == 8 and len(p["heatmap"]) == 7 and len(p["heatmap"][0]) == 24
    now = datetime.now(UTC)
    assert sum(d["queries"] for d in p["daily"]) == 8
    assert p["daily"][-1]["day"] in {now.date().isoformat(), (now - timedelta(days=1)).date().isoformat()}
    cell = p["heatmap"][now.weekday()][now.hour] + p["heatmap"][(now - timedelta(hours=1)).weekday()][(now - timedelta(hours=1)).hour]
    assert cell == 8, "all queries ran in the current or previous UTC hour"
    # compute used
    assert p["cost_usd"] >= 0 and t["cpu_s"] >= 0
    ev.step(f"profile: {t['queries']} queries, {t['failed']} failed, cpu {t['cpu_s']:.3f}s, wall {t['wall_s']:.2f}s, "
            f"cost ${p['cost_usd']:.8f}, sources {srcs}")

    # the user list and the per-fingerprint drill-down
    users = {x["user"]: x for x in api.json_ok("GET", "/api/v1/user_profile/users", params={"q": u})["items"]}
    assert users[u]["queries"] == 8 and users[u]["top_source"] == nb
    drill = api.json_ok("GET", f"/api/v1/user_profile/users/{u}/queries", params={"fingerprint": fps[0]["fingerprint"]}, user=u)
    assert {i["query_id"] for i in drill["items"]} == set(a_ids)
    failed = api.json_ok("GET", f"/api/v1/user_profile/users/{u}/queries", params={"state": "failed"}, user=u)
    assert [i["query_id"] for i in failed["items"]] == [bad["query_id"]]
    # query history sees the same runs through its own error summary
    top = api.json_ok("GET", "/api/v1/query_history/errors/top", params={"since": "1h"})
    assert any(e["sample_query_id"] for e in top["items"])
    sim = api.json_ok("GET", f"/api/v1/query_history/similar/{a_ids[-1]}")
    assert {s["query_id"] for s in sim} >= set(a_ids[:-1])

    # privacy: a profile is visible to its owner and to admins only
    assert api.get(f"/api/v1/user_profile/users/{u}/profile", user=other).status_code == 403
    assert api.get(f"/api/v1/user_profile/users/{u}/profile", user="admin").status_code == 200
    ev.step("another non-admin user gets 403 on this profile; owner and admin get 200")


# ------------------------------------------------------------------------------------------------ S3.2
def _post_pair(api, qid, sql, user, wall, end, **kw):
    common = dict(query_id=qid, sql=sql, user=user, source="accept-s3-anomaly", wall_s=wall, end_time=end,
                  catalog="iceberg", schema=SCHEMA, cpu_s=wall * 0.8, **kw)
    api.json_ok("POST", "/api/v1/events/trino", json=make_trino_event(kind="created", **{k: v for k, v in common.items() if k not in ("cpu_s",)}))
    api.json_ok("POST", "/api/v1/events/trino", json=make_trino_event(kind="completed", **common))


def _plan(names):
    import json
    def node(i, ns):
        return {"id": str(i), "name": ns[0], "descriptor": {}, "outputs": [], "details": [], "estimates": [],
                "children": [node(i + 1, ns[1:])] if len(ns) > 1 else []}
    return json.dumps({"0": node(0, ["Output", *names])})


def test_real_slow_run_flagged_with_ratio_and_ack(api, trino, wait_until, evidence):
    ev = evidence("S3.2")
    u, alias = f"accept_s3_anom_{uid()}", f"c_{uid()}"
    cfg = api.json_ok("GET", "/api/v1/anomalies/settings")
    assert cfg["min_runs"] == 10
    ev.step(f"11 baseline runs of one fingerprint (~1.2s) then one 40x-heavier run, user {u}")
    for _ in range(11):
        trino(heavy_sql(alias, 1), user=u, source="accept-s3-anomaly")
    slow = trino(heavy_sql(alias, 60), user=u, source="accept-s3-anomaly")
    qid = slow["query_id"]

    d = wait_until(lambda: (lambda r: r.json() if r.status_code == 200 else None)(api.get(f"/api/v1/anomalies/{qid}")),
                   timeout=150, interval=5, desc="the anomalies worker (60s) to flag the slow run")
    a = d["anomaly"]
    ev.data("anomaly", a)
    ev.data("baseline", d["baseline"])
    assert a["direction"] == "slower" and a["user_name"] == u
    assert a["ratio"] >= 2.5 and a["zscore"] > 3.5 and a["wall_s"] >= 2
    assert a["cause"] in {"queueing", "plan_change", "data_growth", "planning_slow", "connector_latency", "unknown"}
    assert d["baseline"]["n"] >= 10 and 0.5 < d["baseline"]["median_wall"] < 4
    assert len(d["runs"]) >= 12 and d["runs"][-1]["query_id"] == qid, "run history ends with the outlier"
    ev.step(f"flagged: ratio {a['ratio']:.1f}, z {a['zscore']:.1f}, severity {a['severity']}, cause {a['cause']} {a['cause_details']}")
    base = api.json_ok("GET", f"/api/v1/anomalies/baselines/{a['fingerprint']}")
    assert base["median_wall"] == d["baseline"]["median_wall"]

    openl = api.json_ok("GET", "/api/v1/anomalies", params={"user": u})["items"]
    assert [x["query_id"] for x in openl] == [qid]
    api.json_ok("POST", f"/api/v1/anomalies/{a['id']}/ack")
    assert api.json_ok("GET", "/api/v1/anomalies", params={"user": u})["items"] == [], "acked anomaly leaves the open list"
    allx = api.json_ok("GET", "/api/v1/anomalies", params={"user": u, "status": "all"})["items"]
    assert allx and allx[0]["acknowledged_by"] == "admin"
    ev.step("ack removed it from the open list; status=all still shows it with acknowledged_by")


def test_anomaly_causes_and_non_flags(api, wait_until, evidence):
    ev = evidence("S3.2")
    u = f"accept_s3_anomsyn_{uid()}"
    now = datetime.now(UTC)
    n = [0]

    def post(sql, wall, **kw):
        n[0] += 1
        qid = f"{now:%Y%m%d_%H%M%S}_{n[0]:05d}_a{uid()[:4]}"
        _post_pair(api, qid, sql, u, wall, datetime.now(UTC), **kw)
        return qid

    # fingerprints differ by alias; the 4 scenarios share the user so the list can be filtered
    q_sql = f"SELECT count(*) AS q_{uid()} FROM iceberg.{SCHEMA}.syn_q"
    p_sql = f"SELECT count(*) AS p_{uid()} FROM iceberg.{SCHEMA}.syn_p"
    n_sql = f"SELECT count(*) AS n_{uid()} FROM iceberg.{SCHEMA}.syn_n"
    m_sql = f"SELECT count(*) AS m_{uid()} FROM iceberg.{SCHEMA}.syn_m"
    plan_a, plan_b = _plan(["Aggregate", "ScanFilterProject"]), _plan(["Aggregate", "Join", "ScanFilterProject"])

    ev.step("min_runs: only 5 prior runs of fingerprint M, then a 40s run (4x) -> must NOT be flagged")
    for i in range(5):
        post(m_sql, 10.0 + i * 0.1)
    m_out = post(m_sql, 40.0)

    ev.step("queueing: 12 runs ~10s, one 10.5s (not flagged), then 50s run with 40s queued")
    for i in range(12):
        post(q_sql, 10.0 + (i % 3) * 0.2)
    q_near = post(q_sql, 10.5)
    q_out = post(q_sql, 50.0, queuedTime=40.0)

    ev.step("plan_change: 12 runs ~10s on plan A then a 40s run on plan B")
    for i in range(12):
        post(p_sql, 10.0 + (i % 3) * 0.2, json_plan=plan_a)
    p_out = post(p_sql, 40.0, json_plan=plan_b)

    ev.step("faster: 12 runs ~20s then a 2s run")
    for i in range(12):
        post(n_sql, 20.0 + (i % 3) * 0.3)
    n_out = post(n_sql, 2.0)

    def got(qid):
        r = api.get(f"/api/v1/anomalies/{qid}")
        return r.json()["anomaly"] if r.status_code == 200 else None

    q, p, f = (wait_until(lambda qid=qid: got(qid), timeout=150, interval=5, desc=f"anomaly for {qid}")
               for qid in (q_out, p_out, n_out))
    ev.data("anomalies", {"queueing": q, "plan_change": p, "faster": f})
    assert q["direction"] == "slower" and q["cause"] == "queueing" and q["ratio"] >= 4
    assert q["cause_details"], "evidence for the cause is stored"
    assert p["direction"] == "slower" and p["cause"] == "plan_change", p
    assert f["direction"] == "faster" and f["ratio"] <= 0.5, f
    assert got(m_out) is None, "below min_runs must never be flagged"
    assert got(q_near) is None, "10.5s against a ~10s baseline is not an anomaly"
    listed = {a["query_id"]: a["cause"] for a in
              api.json_ok("GET", "/api/v1/anomalies", params={"user": u, "cause": "queueing"})["items"]}
    assert listed == {q_out: "queueing"}
    ev.step(f"causes: queueing={q['cause']}, plan_change={p['cause']}, faster ratio {f['ratio']:.2f}; M and 10.5s not flagged")


# ------------------------------------------------------------------------------------------------ S3.5
def test_workload_types_and_apps_classified(api, trino, wait_until, evidence):
    ev = evidence("S3.5")
    r = uid()
    users = {k: f"accept_s3_wl_{k}_{r}" for k in ("dash", "flow", "adhoc", "prod", "custom")}
    app = f"accept_s3_app_{r}"
    api.json_ok("GET", "/api/v1/workload_classifier/rules")
    before = {(i["key"]): int(i["queries"]) for i in api.json_ok(
        "GET", "/api/v1/workload_classifier/breakdown", params={"group_by": "type", "since": "1h"})["items"]}

    rule = api.json_ok("POST", "/api/v1/workload_classifier/rules", json={
        "priority": 1, "name": f"accept_s3_custom_{r}", "workload_type": "prod_app", "match_field": "source",
        "match_op": "prefix", "pattern": f"accept-s3-svc-{r}", "criticality": "critical"})
    try:
        t = api.json_ok("POST", "/api/v1/workload_classifier/rules/test",
                        json={"source": f"accept-s3-svc-{r}-x", "user": "x"})
        assert t["workload_type"] == "prod_app" and t["criticality"] == "critical" and t["matched"]
        assert api.json_ok("POST", "/api/v1/workload_classifier/rules/test", json={"source": "tableau-server"})["workload_type"] == "dashboard"

        sql = "SELECT count(*) FROM tpch.tiny.nation WHERE nationkey >= {}"
        ev.step("run the same query shape from a dashboard, a workflow, an interactive client, a tagged prod app, a custom-rule app")
        for i in range(3):
            trino(sql.format(i), user=users["dash"], source="tableau", client_tags=[f"app:{app}"])
            trino(sql.format(i), user=users["flow"], source="airflow")
        for i in range(2):
            trino(sql.format(i), user=users["adhoc"], source="trino-cli")
            trino(sql.format(i), user=users["prod"], source="accept-s3-other", client_tags=["prod"])
        trino(sql.format(1), user=users["custom"], source=f"accept-s3-svc-{r}-x")

        want = {"dash": "dashboard", "flow": "workflow", "adhoc": "adhoc", "prod": "prod_app", "custom": "prod_app"}

        def by_user():
            bd = api.json_ok("GET", "/api/v1/workload_classifier/breakdown", params={"group_by": "user", "since": "1h"})["items"]
            return {i["key"]: int(i["queries"]) for i in bd}

        wait_until(lambda: all(by_user().get(users[k], 0) >= (3 if k in ("dash", "flow") else 2 if k in ("adhoc", "prod") else 1)
                               for k in users), timeout=90, interval=3, desc="classifier worker to process the queries")
        # type per user: the profile's workload_mix is the per-user view of the classification
        for k, typ in want.items():
            def top_type(k=k):
                mix = api.json_ok("GET", f"/api/v1/user_profile/users/{users[k]}/profile", user="admin").get("workload_mix")
                return mix[0]["workload_type"] if mix else None

            wait_until(lambda typ=typ: top_type() == typ, timeout=150, interval=10, desc=f"{k} classified as {typ} (60s profile cache)")
        after = {i["key"]: int(i["queries"]) for i in api.json_ok(
            "GET", "/api/v1/workload_classifier/breakdown", params={"group_by": "type", "since": "1h"})["items"]}
        for typ, add in {"dashboard": 3, "workflow": 3, "adhoc": 2, "prod_app": 3}.items():
            assert after.get(typ, 0) - before.get(typ, 0) >= add, (typ, before, after)
        apps = {i["key"] for i in api.json_ok("GET", "/api/v1/workload_classifier/breakdown",
                                             params={"group_by": "app", "since": "1h"})["items"]}
        assert app in apps, "app: tag becomes the application name"
        srcs = {s["source"]: s["source_workload_type"] for s in api.json_ok("GET", "/api/v1/workload_classifier/sources", params={"since": "1h"})["items"]}
        assert srcs["tableau"] == "dashboard" and srcs["airflow"] == "workflow" and srcs["trino-cli"] == "adhoc"
        ev.data("breakdown_delta", {k: after.get(k, 0) - before.get(k, 0) for k in after})
        ev.step(f"per-user types {want}; type breakdown grew {ev.rec.data['breakdown_delta']}")
    finally:
        api.delete(f"/api/v1/workload_classifier/rules/{rule['id']}")


def test_dashboard_failures_show_impact(api, trino, wait_until, evidence):
    ev = evidence("S3.5")
    r = uid()
    app, tbl = f"accept_s3_dash_{r}", f"accept_s3_impact_{r}"
    user = f"accept_s3_impact_{r}"
    fq = f"iceberg.{SCHEMA}.{tbl}"
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    trino(f"CREATE TABLE {fq} AS SELECT nationkey AS k, name FROM tpch.tiny.nation")
    try:
        ev.step(f"dashboard {app} (source tableau, app tag) reads {fq} fine once, then fails 3x at runtime (analysis failures carry no table list)")
        trino(f"SELECT count(*) FROM {fq}", user=user, source="tableau", client_tags=[f"app:{app}"])
        for i in range(3):
            bad = trino(f"SELECT k / (k - k) + {i} FROM {fq}", user=user, source="tableau", client_tags=[f"app:{app}"], check=False)
            assert bad["error"]

        aff = wait_until(lambda: [a for a in api.json_ok("GET", "/api/v1/workload_classifier/affected", params={"table": fq})["items"]
                                  if a["app_name"] == app] or None,
                         timeout=60, interval=3, desc="affected-apps lookup to see the dashboard")
        assert aff[0]["workload_type"] == "dashboard" and aff[0]["queries"] >= 1
        ev.step(f"classifier/affected for {fq}: {aff[0]}")

        def red():
            b = api.json_ok("GET", "/api/v1/workload_impact/status-board")["items"]
            return next((a for a in b if a["app_name"] == app and a["status"] == "red"), None)

        row = wait_until(red, timeout=180, interval=5, desc="workload_impact worker (60s) to open an incident for the dashboard")
        ev.data("status_board_row", row)
        assert row["workload_type"] == "dashboard" and row["failures"] >= 3 and row["incidents"]
        detail = api.json_ok("GET", f"/api/v1/workload_impact/apps/{app}")
        assert detail["status"] == "red" and detail["failures_last_hour"] >= 3
        w = detail["windows"][0]
        assert w["failures"] >= 3 and user in w["users"] and fq in w["tables"] and w["error_code"] == "DIVISION_BY_ZERO", w
        inc = api.json_ok("GET", "/api/v1/workload_impact/incidents")["items"]
        mine = [i for i in inc if app in str(i["dedup_key"])]
        assert mine, inc
        ev.step(f"status board: {app} red, incident '{mine[0]['title']}', users {w['users']}, tables {w['tables']}")
        for i in mine:
            api.post(f"/api/v1/incidents/{i['id']}/resolve", json={"resolution": "acceptance cleanup"})
    finally:
        trino(f"DROP TABLE IF EXISTS {fq}", check=False)


# ------------------------------------------------------------------------------------------------ S3.6
def test_usage_analytics_for_published_data(api, trino, wait_until, evidence):
    ev = evidence("S3.6")
    r = uid()
    hot, cold, idle = (f"accept_s3_{n}_{r}" for n in ("hot", "cold", "idle"))
    f = {n: f"iceberg.{SCHEMA}.{t}" for n, t in (("hot", hot), ("cold", cold), ("idle", idle))}
    u1, u2, u3 = (f"accept_s3_use_{i}_{r}" for i in (1, 2, 3))
    prod_id = None
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    try:
        for t in f.values():
            trino(f"CREATE TABLE {t} AS SELECT nationkey AS k, name AS v FROM tpch.tiny.nation")
        ev.step("hot read 4x by 3 users (only column k), cold read once, one join of both, idle never read")
        trino(f"SELECT k FROM {f['hot']} WHERE k > 1", user=u1)
        trino(f"SELECT k FROM {f['hot']} WHERE k > 2", user=u1)
        trino(f"SELECT k FROM {f['hot']} WHERE k > 3", user=u2)
        trino(f"SELECT k FROM {f['hot']} WHERE k > 4", user=u3)
        trino(f"SELECT v FROM {f['cold']}", user=u2)
        trino(f"SELECT h.k FROM {f['hot']} h JOIN {f['cold']} c ON h.k = c.k", user=u3)

        def usage():
            res = api.json_ok("GET", f"/api/v1/usage/tables/{f['hot']}/usage")
            return res if res["totals"]["queries"] >= 5 else None

        hu = wait_until(usage, timeout=90, interval=3, desc="usage ingest (10s poll)")
        wait_until(lambda: api.json_ok("GET", f"/api/v1/usage/tables/{f['cold']}/usage")["totals"]["queries"] >= 2,
                   timeout=60, interval=3, desc="cold usage")
        assert hu["totals"]["queries"] == 5 and hu["totals"]["users"] == 3, hu["totals"]
        tu = {x["user_name"]: x["queries"] for x in hu["top_users"]}
        assert tu == {u1: 2, u2: 1, u3: 2}, tu
        assert hu["series"][-1]["queries"] == 5 and hu["series"][-1]["users"] == 3
        ev.data("hot_usage", hu)

        top = api.json_ok("GET", "/api/v1/usage/tables/top", params={"since": "1d", "limit": 500})["items"]
        order = [x["fqn"] for x in top]
        assert order.index(f["hot"]) < order.index(f["cold"]), "most-queried first"
        row = next(x for x in top if x["fqn"] == f["hot"])
        assert row["queries"] == 5 and row["distinct_users"] == 3 and row["failed"] == 0
        byu = [x["fqn"] for x in api.json_ok("GET", "/api/v1/usage/tables/top", params={"since": "1d", "limit": 500, "by": "users"})["items"]]
        assert f["hot"] in byu
        cat = api.json_ok("GET", "/api/v1/usage/tables/top", params={"since": "1d", "catalog": "iceberg", "limit": 500})["items"]
        assert all(x["fqn"].startswith("iceberg.") for x in cat) and f["hot"] in {x["fqn"] for x in cat}

        cols = {c["column_name"]: c["queries"] for c in api.json_ok("GET", "/api/v1/usage/columns", params={"table": f["hot"]})["items"]}
        assert cols.get("k") == 5, cols
        tr = {x["fqn"]: x for x in api.json_ok("GET", "/api/v1/usage/trending", params={"window": 7, "limit": 200})["items"]}
        assert tr[f["hot"]]["current"] == 5 and tr[f["hot"]]["previous"] == 0 and len(tr[f["hot"]]["spark"]) == 14
        un = {x["fqn"]: x for x in api.json_ok("GET", "/api/v1/usage/unused", params={"days": 1, "limit": 2000})["items"]}
        assert f["idle"] in un and f["hot"] not in un and un[f["idle"]]["last_used"] is None, "never-read table is flagged unused"
        pop = api.json_ok("GET", "/api/v1/usage/popularity", params={"fqns": f"{f['hot']},{f['idle']}"})["items"]
        assert {x["fqn"] for x in pop} == {f["hot"], f["idle"]}

        ev.step("publish a data product from hot+cold and read its usage (join counted once)")
        prod = api.json_ok("POST", "/api/v1/usage/products", json={
            "name": f"accept_s3_product_{r}", "description": "acceptance", "members": [f["hot"], f["cold"]]})
        prod_id = prod["id"]
        pu = api.json_ok("GET", f"/api/v1/usage/products/{prod_id}/usage")
        ev.data("product_usage", pu)
        assert pu["queries"] == 6 and pu["users"] == 3, pu  # 5 hot + 1 cold-only; the join touches both but is one query
        assert {m["fqn"] for m in pu["members"]} == {f["hot"], f["cold"]} if pu["members"] and isinstance(pu["members"][0], dict) else True
        ev.step(f"product usage: {pu['queries']} distinct queries by {pu['users']} users")
    finally:
        if prod_id:
            api.delete(f"/api/v1/usage/products/{prod_id}")
        for t in f.values():
            trino(f"DROP TABLE IF EXISTS {t}", check=False)
