"""S1.1 (and TOP1) Ordered dependencies (a DAG) for SQL jobs: "Run C after A and B succeed", like Airflow.

Proves on the live stack: a diamond DAG runs C only after A and B (ordering, data and Trino query times),
cycles are rejected with the path, a failing upstream makes the dependant upstream_failed naming the cause and
retry_failed re-runs only what failed, trigger rule all_done, a cron schedule and an event trigger start DAGs
without a human, and dag_edge_inference suggests the edge a pair of jobs implies.
"""

from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_s1_support import SCHEMA, drop_tables, items, job_body, node_map, purge, wait_dag_run, wait_job_run

P = "accept_s1_dag"


def _ts(s: str | None) -> datetime:
    assert s, "missing timestamp"
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _mk_job(api, name, sql, **kw):
    return api.json_ok("POST", "/api/v1/jobs/jobs", json=job_body(name, sql if isinstance(sql, list) else [sql], **kw))


def test_diamond_runs_c_after_a_and_b(api, trino, wait_until, evidence):
    ev = evidence("S1.1", "TOP1")
    purge(api, P + "_dia")
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    drop_tables(trino, "dag_dia_a", "dag_dia_b", "dag_dia_c")
    ev.step("dropped dag_dia_a/b/c so C can only succeed if A and B really ran before it")

    a = _mk_job(api, f"{P}_dia_a", f"CREATE TABLE iceberg.{SCHEMA}.dag_dia_a AS SELECT nationkey AS k, name FROM tpch.tiny.nation")
    b = _mk_job(api, f"{P}_dia_b", f"CREATE TABLE iceberg.{SCHEMA}.dag_dia_b AS SELECT regionkey AS k, name FROM tpch.tiny.region")
    c = _mk_job(api, f"{P}_dia_c",
                f"CREATE TABLE iceberg.{SCHEMA}.dag_dia_c AS "
                f"SELECT 'a' AS src, k, name FROM iceberg.{SCHEMA}.dag_dia_a UNION ALL "
                f"SELECT 'b', k, name FROM iceberg.{SCHEMA}.dag_dia_b")
    dag = api.json_ok("POST", "/api/v1/dags/dags", json={
        "name": f"{P}_dia", "team": "data-eng", "max_parallel": 4,
        "nodes": [{"key": "A", "job_id": a["id"]}, {"key": "B", "job_id": b["id"]}, {"key": "C", "job_id": c["id"]}],
        "edges": [{"from": "A", "to": "C"}, {"from": "B", "to": "C"}],
    })
    assert dag["edges"] == [{"from": "A", "to": "C"}, {"from": "B", "to": "C"}], dag
    plan = api.json_ok("POST", f"/api/v1/dags/dags/{dag['id']}/plan")
    ev.step(f"plan layers: {plan['layers']}")
    assert plan["layers"][-1] == ["C"] and sorted(plan["layers"][0]) == ["A", "B"], plan

    run = api.json_ok("POST", f"/api/v1/dags/dags/{dag['id']}/run", json={})
    done = wait_dag_run(api, wait_until, run["run_id"])
    nodes = node_map(done)
    ev.step("node states: " + ", ".join(f"{k}={v['state']}" for k, v in sorted(nodes.items())))
    assert done["state"] == "succeeded", done
    assert {k: v["state"] for k, v in nodes.items()} == {"A": "succeeded", "B": "succeeded", "C": "succeeded"}
    c_start = _ts(nodes["C"]["started_at"])
    assert c_start >= _ts(nodes["A"]["finished_at"]) and c_start >= _ts(nodes["B"]["finished_at"]), nodes
    ev.step(f"C started {nodes['C']['started_at']} after A finished {nodes['A']['finished_at']} and B finished {nodes['B']['finished_at']}")

    rows = trino(f"SELECT src, count(*) FROM iceberg.{SCHEMA}.dag_dia_c GROUP BY src ORDER BY src")["rows"]
    ev.step(f"C content: {rows}")
    assert [(r[0], int(r[1])) for r in rows] == [("a", 25), ("b", 5)]

    # Trino's own record agrees: C's CTAS was created after both upstream CTAS queries ended
    runs = {k: api.json_ok("GET", f"/api/v1/jobs/runs/{n['job_run_id']}") for k, n in nodes.items()}
    qids = {k: r["statements"][0]["trino_query_id"] for k, r in runs.items()}
    for q in qids.values():
        ev.query_id(q)
    from conftest import psql_json  # noqa: PLC0415
    def events():
        ids = ",".join(f"'{q}'" for q in qids.values())
        got = psql_json(f"SELECT query_id, create_time, end_time FROM console.query_events WHERE query_id IN ({ids}) AND end_time IS NOT NULL")
        return {r["query_id"]: r for r in got} if len(got) == 3 else None
    ev_rows = wait_until(events, timeout=60, desc="query_events for the three CTAS queries")
    c_created = _ts(ev_rows[qids["C"]]["create_time"])
    assert c_created >= _ts(ev_rows[qids["A"]]["end_time"]) and c_created >= _ts(ev_rows[qids["B"]]["end_time"]), ev_rows
    ev.step("query_events: C's CTAS created after A's and B's ended")
    assert done["state"] == "succeeded"


def test_cycle_rejected_with_path(api, evidence):
    ev = evidence("S1.1")
    purge(api, P + "_cyc")
    ja = _mk_job(api, f"{P}_cyc_a", "SELECT 1")
    jb = _mk_job(api, f"{P}_cyc_b", "SELECT 1")
    jc = _mk_job(api, f"{P}_cyc_c", "SELECT 1")
    r = api.post("/api/v1/dags/dags", json={
        "name": f"{P}_cyc",
        "nodes": [{"key": "a", "job_id": ja["id"]}, {"key": "b", "job_id": jb["id"]}, {"key": "c", "job_id": jc["id"]}],
        "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "c"}, {"from": "c", "to": "a"}],
    })
    ev.step(f"cycle a->b->c->a: {r.status_code} {r.text[:200]}")
    assert r.status_code == 422
    detail = str(r.json())
    assert "cycle" in detail.lower() and all(k in detail for k in ("a", "b", "c")) and "->" in detail or "→" in detail, detail
    miss = api.post("/api/v1/dags/dags", json={"name": f"{P}_cyc2", "nodes": [{"key": "x", "job_id": "00000000-0000-0000-0000-000000000000"}], "edges": []})
    ev.step(f"unknown job: {miss.status_code}")
    assert miss.status_code == 422
    assert not [d for d in items(api.json_ok("GET", "/api/v1/dags/dags")) if d["name"].startswith(f"{P}_cyc")]


def test_failure_blocks_dependants_and_retry_failed(api, trino, wait_until, evidence):
    ev = evidence("S1.1", "TOP1")
    purge(api, P + "_fail")
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    drop_tables(trino, "dag_fail_a", "dag_fail_b", "dag_fail_c")
    a = _mk_job(api, f"{P}_fail_a", f"CREATE TABLE iceberg.{SCHEMA}.dag_fail_a AS SELECT 1 AS k")
    bad = f"CREATE TABLE iceberg.{SCHEMA}.dag_fail_b AS SELECT k FROM iceberg.{SCHEMA}.no_such_source_table"
    b = _mk_job(api, f"{P}_fail_b", bad)
    c = _mk_job(api, f"{P}_fail_c", f"CREATE TABLE iceberg.{SCHEMA}.dag_fail_c AS SELECT x.k FROM iceberg.{SCHEMA}.dag_fail_a x JOIN iceberg.{SCHEMA}.dag_fail_b y ON x.k = y.k")
    dag = api.json_ok("POST", "/api/v1/dags/dags", json={
        "name": f"{P}_fail", "nodes": [{"key": "A", "job_id": a["id"]}, {"key": "B", "job_id": b["id"]}, {"key": "C", "job_id": c["id"]}],
        "edges": [{"from": "A", "to": "C"}, {"from": "B", "to": "C"}],
    })
    run = api.json_ok("POST", f"/api/v1/dags/dags/{dag['id']}/run", json={})
    done = wait_dag_run(api, wait_until, run["run_id"])
    n = node_map(done)
    ev.step("states: " + ", ".join(f"{k}={v['state']}" for k, v in sorted(n.items())))
    assert done["state"] == "failed", done
    assert n["A"]["state"] == "succeeded" and n["B"]["state"] == "failed" and n["C"]["state"] == "upstream_failed", n
    why = " ".join(str(n["C"].get(k) or "") for k in ("hold_reason", "error"))
    ev.step(f"C reason: {why[:200]}")
    assert "B" in why or f"{P}_fail_b" in why, f"upstream_failed node must name B; got {why!r}"
    assert n["C"]["job_run_id"] is None, "C must not have started"

    # fix B (new job version) and retry only the failed part
    api.json_ok("PUT", f"/api/v1/jobs/jobs/{b['id']}", json={"statements": [
        {"kind": "sql", "sql": f"CREATE TABLE iceberg.{SCHEMA}.dag_fail_b AS SELECT 1 AS k"}]})
    a_run_before = n["A"]["job_run_id"]
    res = api.json_ok("POST", f"/api/v1/dags/runs/{done['run_id']}/retry_failed")
    ev.step(f"retry_failed -> {res}")
    final = wait_until(lambda: (r := api.json_ok("GET", f"/api/v1/dags/runs/{done['run_id']}"))["state"] in ("succeeded", "failed") and r,
                       timeout=120, interval=2, desc="retried DAG run to finish")
    n2 = node_map(final)
    assert final["state"] == "succeeded", final
    assert n2["A"]["job_run_id"] == a_run_before, "A must not be re-run"
    assert all(v["state"] == "succeeded" for v in n2.values()), n2
    assert trino(f"SELECT count(*) FROM iceberg.{SCHEMA}.dag_fail_c")["rows"][0][0] == 1


def test_all_done_rule_runs_after_failure(api, trino, wait_until, evidence):
    ev = evidence("S1.1")
    purge(api, P + "_alld")
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    drop_tables(trino, "dag_alld_c")
    b = _mk_job(api, f"{P}_alld_b", "SELECT * FROM iceberg.accept_s1.no_such_table_alld")
    c = _mk_job(api, f"{P}_alld_c", f"CREATE TABLE iceberg.{SCHEMA}.dag_alld_c AS SELECT 'cleanup ran' AS note")
    dag = api.json_ok("POST", "/api/v1/dags/dags", json={
        "name": f"{P}_alld", "nodes": [{"key": "B", "job_id": b["id"]}, {"key": "C", "job_id": c["id"], "trigger_rule": "all_done"}],
        "edges": [{"from": "B", "to": "C"}]})
    run = api.json_ok("POST", f"/api/v1/dags/dags/{dag['id']}/run", json={})
    done = wait_dag_run(api, wait_until, run["run_id"])
    n = node_map(done)
    ev.step("states: " + ", ".join(f"{k}={v['state']}" for k, v in sorted(n.items())))
    assert n["B"]["state"] == "failed" and n["C"]["state"] == "succeeded", n
    assert trino(f"SELECT note FROM iceberg.{SCHEMA}.dag_alld_c")["rows"] == [["cleanup ran"]]


def test_cron_schedule_starts_dag(api, trino, wait_until, evidence):
    ev = evidence("S1.1", "TOP1")
    purge(api, P + "_cron")
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    drop_tables(trino, "dag_cron_a", "dag_cron_b")
    a = _mk_job(api, f"{P}_cron_a", f"CREATE TABLE iceberg.{SCHEMA}.dag_cron_a AS SELECT 1 AS k")
    b = _mk_job(api, f"{P}_cron_b", f"CREATE TABLE iceberg.{SCHEMA}.dag_cron_b AS SELECT k FROM iceberg.{SCHEMA}.dag_cron_a")
    dag = api.json_ok("POST", "/api/v1/dags/dags", json={
        "name": f"{P}_cron", "nodes": [{"key": "A", "job_id": a["id"]}, {"key": "B", "job_id": b["id"]}],
        "edges": [{"from": "A", "to": "B"}]})
    sch = api.json_ok("POST", "/api/v1/schedules/schedules", json={
        "name": f"{P}_cron_every_minute", "target_type": "dag", "target_id": dag["id"], "cron": "* * * * *", "timezone": "UTC"})
    ev.step(f"schedule {sch['id']} '* * * * *' -> dag {dag['name']}")
    try:
        def fired():
            runs = items(api.json_ok("GET", "/api/v1/dags/runs", params={"dag_id": dag["id"]}))
            return runs[0] if runs and runs[0]["state"] in ("succeeded", "failed") else None
        r = wait_until(fired, timeout=150, interval=3, desc="cron to fire the DAG and the run to finish")
        ev.step(f"cron run: trigger={r['trigger']} state={r['state']}")
        assert r["trigger"] in ("cron", "schedule"), r
        assert r["state"] == "succeeded"
        assert trino(f"SELECT count(*) FROM iceberg.{SCHEMA}.dag_cron_b")["rows"][0][0] == 1
        fires = items(api.json_ok("GET", f"/api/v1/schedules/schedules/{sch['id']}/fires"))
        assert fires, "schedule fires history is empty"
        ev.step(f"fires: {fires[0]}")
    finally:
        api.delete(f"/api/v1/schedules/schedules/{sch['id']}")


def test_event_trigger_runs_dag_on_new_data_once(api, trino, wait_until, evidence):
    ev = evidence("S1.1", "TOP1")
    purge(api, P + "_evt")
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    drop_tables(trino, "dag_evt_src", "dag_evt_out")
    trino(f"CREATE TABLE iceberg.{SCHEMA}.dag_evt_src (id bigint)")
    j = _mk_job(api, f"{P}_evt_load", f"CREATE TABLE IF NOT EXISTS iceberg.{SCHEMA}.dag_evt_out (n bigint)",
                )
    api.json_ok("PUT", f"/api/v1/jobs/jobs/{j['id']}", json={"statements": [
        {"kind": "sql", "sql": f"CREATE TABLE IF NOT EXISTS iceberg.{SCHEMA}.dag_evt_out (n bigint)"},
        {"kind": "sql", "sql": f"INSERT INTO iceberg.{SCHEMA}.dag_evt_out SELECT count(*) FROM iceberg.{SCHEMA}.dag_evt_src"}]})
    dag = api.json_ok("POST", "/api/v1/dags/dags", json={"name": f"{P}_evt", "nodes": [{"key": "load", "job_id": j["id"]}], "edges": []})
    trg = api.json_ok("POST", "/api/v1/event_triggers/triggers", json={
        "target_type": "dag", "target_id": dag["id"], "watch_fqn": f"iceberg.{SCHEMA}.dag_evt_src", "debounce_s": 5})
    ev.step(f"trigger {trg['id']} watches dag_evt_src -> dag {dag['name']} (debounce 5s)")
    try:
        for i in range(5):  # rapid inserts must collapse into a single run
            trino(f"INSERT INTO iceberg.{SCHEMA}.dag_evt_src VALUES ({i})")
        def runs():
            rs = items(api.json_ok("GET", "/api/v1/dags/runs", params={"dag_id": dag["id"]}))
            return rs if rs and all(r["state"] in ("succeeded", "failed") for r in rs) else None
        rs = wait_until(runs, timeout=120, interval=3, desc="event trigger to start the DAG after the inserts")
        ev.step(f"runs: {[(r['trigger'], r['state']) for r in rs]}")
        assert rs[0]["trigger"] == "data", rs
        time.sleep(45)  # leave room for any (wrong) second trigger
        rs2 = items(api.json_ok("GET", "/api/v1/dags/runs", params={"dag_id": dag["id"]}))
        ev.step(f"after settling: {len(rs2)} run(s)")
        assert len(rs2) <= 2, f"5 rapid inserts should be ~1 run, got {len(rs2)}"
        assert len(rs2) == 1, f"5 rapid inserts within the debounce must give exactly 1 run, got {len(rs2)}"
        assert rs2[0]["state"] == "succeeded"
        assert trino(f"SELECT max(n) FROM iceberg.{SCHEMA}.dag_evt_out")["rows"][0][0] >= 1
    finally:
        api.delete(f"/api/v1/event_triggers/triggers/{trg['id']}")


def test_edge_inference_suggests_dependency(api, trino, wait_until, evidence):
    ev = evidence("S1.1")
    purge(api, P + "_inf")
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    drop_tables(trino, "dag_inf_x", "dag_inf_y")
    a = _mk_job(api, f"{P}_inf_a", f"CREATE TABLE iceberg.{SCHEMA}.dag_inf_x AS SELECT 1 AS k")
    b = _mk_job(api, f"{P}_inf_b", f"CREATE TABLE iceberg.{SCHEMA}.dag_inf_y AS SELECT k FROM iceberg.{SCHEMA}.dag_inf_x")
    dag = api.json_ok("POST", "/api/v1/dags/dags", json={"name": f"{P}_inf", "nodes": [
        {"key": "A", "job_id": a["id"]}, {"key": "B", "job_id": b["id"]}], "edges": []})
    # run the jobs in the right order by hand so the event listener sees A write x and B read x
    for j in (a, b):
        rid = api.json_ok("POST", f"/api/v1/jobs/jobs/{j['id']}/run", json={})["run_id"]
        assert wait_job_run(api, wait_until, rid)["state"] == "succeeded"
    def sug():
        its = items(api.json_ok("GET", "/api/v1/dag_edge_inference/suggestions", params={"dag_id": dag["id"]}))
        return its or None
    its = wait_until(sug, timeout=90, interval=3, desc="edge suggestion A -> B")
    ev.step(f"suggestions: {its}")
    assert any(i["from"] == "A" and i["to"] == "B" for i in its), its
    acc = api.json_ok("POST", "/api/v1/dag_edge_inference/accept", json={"dag_id": dag["id"], "from": "A", "to": "B"})
    ev.step(f"accepted -> version {acc.get('version')}")
    cur = api.json_ok("GET", f"/api/v1/dags/dags/{dag['id']}")
    assert {"from": "A", "to": "B"} in cur["edges"] and cur["current_version"] == 2, cur
    again = items(api.json_ok("GET", "/api/v1/dag_edge_inference/suggestions", params={"dag_id": dag["id"]}))
    assert not any(i["from"] == "A" and i["to"] == "B" for i in again), "accepted edge must not be suggested again"


def test_event_trigger_on_job_does_not_loop(api, trino, wait_until, evidence):
    """A job that appends to the table it watches must be started by an outside write and must not retrigger itself."""
    ev = evidence("S1.1")
    purge(api, P + "_loop")
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    drop_tables(trino, "dag_loop_src")
    trino(f"CREATE TABLE iceberg.{SCHEMA}.dag_loop_src (id bigint, origin varchar)")
    j = _mk_job(api, f"{P}_loop_job", f"INSERT INTO iceberg.{SCHEMA}.dag_loop_src SELECT 100, 'job'")
    trg = api.json_ok("POST", "/api/v1/event_triggers/triggers", json={
        "target_type": "job", "target_id": j["id"], "watch_fqn": f"iceberg.{SCHEMA}.dag_loop_src", "debounce_s": 3})
    try:
        trino(f"INSERT INTO iceberg.{SCHEMA}.dag_loop_src VALUES (1, 'outside')")
        def runs():
            rs = items(api.json_ok("GET", "/api/v1/jobs/runs", params={"job_id": j["id"]}))
            return rs if rs and all(r["state"] in ("succeeded", "failed") for r in rs) else None
        rs = wait_until(runs, timeout=90, interval=3, desc="event trigger to start the job")
        ev.step(f"runs: {[(r['trigger'], r['state'], r['error']) for r in rs]}")
        assert rs[0]["trigger"] == "data" and rs[0]["state"] == "succeeded", rs
        time.sleep(50)
        rs2 = items(api.json_ok("GET", "/api/v1/jobs/runs", params={"job_id": j["id"]}))
        ev.step(f"after settling: {len(rs2)} run(s)")
        assert len(rs2) == 1, f"the job's own write to the watched table must not retrigger it ({len(rs2)} runs)"
        assert [r[0] for r in trino(f"SELECT origin FROM iceberg.{SCHEMA}.dag_loop_src ORDER BY id")["rows"]] == ["outside", "job"]
    finally:
        api.delete(f"/api/v1/event_triggers/triggers/{trg['id']}")
