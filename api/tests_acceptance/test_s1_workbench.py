"""S1.2 Visual workflow workbench: which queries run in what order, what each waits on, what must finish before
the next MV refresh. The workbench (UI) renders the API read models, so this proves those read models are
truthful on the live stack: DAG definition + plan layers (order), per-node state and hold reason for a node that
waits on a failed upstream, the workflow dashboard counts/failing jobs, and the calendar (what runs when,
overlaps, up next).
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_s1_support import SCHEMA, drop_tables, items, job_body, node_map, purge, wait_dag_run  # noqa: E402

P = "accept_s1_wb"


def _job(api, name, sql, **kw):
    return api.json_ok("POST", "/api/v1/jobs/jobs", json=job_body(name, [sql], **kw))


def test_graph_order_and_what_each_node_waits_on(api, trino, wait_until, evidence):
    ev = evidence("S1.2")
    purge(api, P + "_g")
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    drop_tables(trino, "wb_g_src1", "wb_g_src2")
    ok = _job(api, f"{P}_g_ok", f"CREATE TABLE iceberg.{SCHEMA}.wb_g_src1 AS SELECT 1 AS k")
    bad = _job(api, f"{P}_g_bad", f"SELECT * FROM iceberg.{SCHEMA}.wb_g_does_not_exist")
    final = _job(api, f"{P}_g_final", "SELECT 1")
    dag = api.json_ok("POST", "/api/v1/dags/dags", json={
        "name": f"{P}_g", "team": "data-eng", "nodes": [
            {"key": "ok_mv", "job_id": ok["id"]}, {"key": "bad_mv", "job_id": bad["id"]},
            {"key": "final_mv", "job_id": final["id"], "hold_until_fresh": True}],
        "edges": [{"from": "ok_mv", "to": "final_mv"}, {"from": "bad_mv", "to": "final_mv"}]})
    # (1) the picture: nodes with their edges and the execution layers
    plan = api.json_ok("POST", f"/api/v1/dags/dags/{dag['id']}/plan")
    ev.step(f"plan layers {plan['layers']}")
    assert sorted(plan["layers"][0]) == ["bad_mv", "ok_mv"] and plan["layers"][1] == ["final_mv"]
    got = api.json_ok("GET", f"/api/v1/dags/dags/{dag['id']}")
    waits_on = {n["key"]: sorted(e["from"] for e in got["edges"] if e["to"] == n["key"]) for n in got["nodes"]}
    ev.step(f"waits on: {waits_on}")
    assert waits_on == {"ok_mv": [], "bad_mv": [], "final_mv": ["bad_mv", "ok_mv"]}
    # (2) a run: the downstream node holds and says exactly what it is waiting for
    run = api.json_ok("POST", f"/api/v1/dags/dags/{dag['id']}/run", json={})
    done = wait_dag_run(api, wait_until, run["run_id"])
    n = node_map(done)
    ev.step("node states " + ", ".join(f"{k}={v['state']}" for k, v in sorted(n.items())) + f"; reason={n['final_mv']['hold_reason']!r}")
    assert done["state"] in ("failed", "held"), done  # a failed node outranks held at run level
    assert n["ok_mv"]["state"] == "succeeded" and n["bad_mv"]["state"] == "failed"
    assert n["final_mv"]["state"] == "held" and n["final_mv"]["job_run_id"] is None
    reason = n["final_mv"]["hold_reason"] or ""
    assert "bad_mv" in reason and "failed" in reason and "does_not_exist" in reason, reason
    # the same run is listed with held/failed counts for the runs table
    row = next(r for r in items(api.json_ok("GET", "/api/v1/dags/runs", params={"dag_id": dag["id"]})) if r["run_id"] == done["run_id"])
    assert row["held_nodes"] == 1 and row["failed_nodes"] == 1, row


def test_dashboard_counts_and_failing_jobs(api, trino, wait_until, evidence):
    ev = evidence("S1.2")
    purge(api, P + "_d")
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    ok = _job(api, f"{P}_d_ok", "SELECT 1")
    bad = _job(api, f"{P}_d_bad", f"SELECT * FROM iceberg.{SCHEMA}.wb_d_missing")
    before = api.json_ok("GET", "/api/v1/workflow_dashboard/summary", params={"window": "1h"})
    for j, n in ((ok, 2), (bad, 1)):
        for _ in range(n):
            rid = api.json_ok("POST", f"/api/v1/jobs/jobs/{j['id']}/run", json={})["run_id"]
            wait_until(lambda rid=rid: api.json_ok("GET", f"/api/v1/jobs/runs/{rid}")["state"] in ("succeeded", "failed"), timeout=60, desc="job run")
    after = api.json_ok("GET", "/api/v1/workflow_dashboard/summary", params={"window": "1h"})
    d_runs = after["by_kind"]["jobs"]["runs"] - before["by_kind"]["jobs"]["runs"]
    d_failed = after["by_kind"]["jobs"]["by_state"].get("failed", 0) - before["by_kind"]["jobs"]["by_state"].get("failed", 0)
    ev.step(f"dashboard 1h jobs runs +{d_runs}, failed +{d_failed}; failing_jobs={[f['job_name'] for f in after['failing_jobs']][:6]}")
    assert d_runs >= 3 and d_failed >= 1, (before["by_kind"], after["by_kind"])
    fj = next((f for f in after["failing_jobs"] if f["job_name"] == f"{P}_d_bad"), None)
    assert fj and fj["failed"] == 1 and fj["runs"] == 1 and "wb_d_missing" in (fj["last_error"] or ""), after["failing_jobs"]
    assert not any(f["job_name"] == f"{P}_d_ok" for f in after["failing_jobs"])


def test_calendar_shows_schedule_occurrences_next_and_overlaps(api, trino, evidence):
    ev = evidence("S1.2")
    purge(api, P + "_c")
    j = _job(api, f"{P}_c_job", "SELECT 1")
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    ids = []
    try:
        hourly = api.json_ok("POST", "/api/v1/schedules/schedules", json={
            "name": f"{P}_c_hourly", "target_type": "job", "target_id": j["id"], "cron": "17 * * * *", "timezone": "UTC"})
        ids.append(hourly["id"])
        occ = items(api.json_ok("GET", "/api/v1/calendar/occurrences", params={
            "from": tomorrow.isoformat().replace("+00:00", "Z"), "to": (tomorrow + timedelta(days=1)).isoformat().replace("+00:00", "Z")}))
        mine = [o for o in occ if o["schedule_id"] == hourly["id"]]
        ev.step(f"hourly '17 * * * *' -> {len(mine)} occurrences tomorrow, first {mine[0]['start'] if mine else None}")
        assert len(mine) == 24 and all(o["state"] == "planned" for o in mine)
        assert mine[0]["start"].endswith("T00:17:00Z") or mine[0]["start"].endswith("T00:17:00+00:00"), mine[0]
        nxt = items(api.json_ok("GET", "/api/v1/calendar/next", params={"limit": 100}))
        assert any(o["schedule_id"] == hourly["id"] for o in nxt), "Up next must list the new schedule"
        # three schedules at the same minute are an overlap the workbench has to flag
        for i in range(3):
            s = api.json_ok("POST", "/api/v1/schedules/schedules", json={
                "name": f"{P}_c_clash{i}", "target_type": "job", "target_id": j["id"], "cron": "41 4 * * *", "timezone": "UTC"})
            ids.append(s["id"])
        lo = tomorrow.replace(hour=4, minute=30)
        conf = items(api.json_ok("GET", "/api/v1/calendar/conflicts", params={
            "from": lo.isoformat().replace("+00:00", "Z"), "to": (lo + timedelta(minutes=30)).isoformat().replace("+00:00", "Z")}))
        ev.step(f"conflicts in 04:30-05:00: {[(c['start'], c['concurrency']) for c in conf]}")
        mine_c = [c for c in conf if set(ids[1:]) <= set(c["schedule_ids"])]
        assert mine_c and mine_c[0]["concurrency"] >= 3, conf
    finally:
        for sid in ids:
            api.delete(f"/api/v1/schedules/schedules/{sid}")
