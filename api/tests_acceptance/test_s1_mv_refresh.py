"""S1.3 Coordinated MV refresh: four MVs each read a different source; a fifth combines them and refreshes only
after all four succeed; it holds, and says why, if any fails.

Managed MVs (versioned CTAS + CREATE OR REPLACE VIEW) stand in for native MVs, which Trino 484 cannot create on the
Iceberg REST catalog (see asks.yaml deferred). Flow: create 4 sources + 4 MVs + the combining MV + an mv_group,
refresh the group, check order and content, then make one source unrefreshable (division by zero) and check the
fifth holds with a reason naming the failed MV while the other three still refresh; fix and recover.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_s1_support import SCHEMA, drop_tables, node_map, purge, wait_dag_run  # noqa: E402

P = "accept_s1_mv"
SRC = [f"mv_src{i}" for i in range(1, 5)]
MVS = [f"{P}_m{i}" for i in range(1, 5)]
FIFTH = f"{P}_combined"


def _fq(n: str) -> str:
    return f"iceberg.{SCHEMA}.{n}"


def _build(api, trino) -> tuple[list[dict], dict, dict]:
    purge(api, P)
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    for m in [FIFTH, *MVS, f"{P}_extra"]:  # views and physical versions left by earlier runs
        for (t,) in trino(f"SHOW TABLES FROM iceberg.{SCHEMA} LIKE '{m}%'")["rows"]:
            trino(f'DROP VIEW IF EXISTS iceberg.{SCHEMA}."{t}"', check=False)
            trino(f'DROP TABLE IF EXISTS iceberg.{SCHEMA}."{t}"', check=False)
    drop_tables(trino, *SRC)
    for i, s in enumerate(SRC, 1):
        trino(f"CREATE TABLE {_fq(s)} AS SELECT * FROM (VALUES ({i}, {i * 10}, 1)) AS t(k, v, d)")
    mvs = []
    for m, s in zip(MVS, SRC, strict=True):
        mvs.append(api.json_ok("POST", "/api/v1/managed_mv/mvs", json={
            "catalog": "iceberg", "schema": SCHEMA, "name": m, "owner": "accept_s1", "team": "data-eng",
            "definition_sql": f"SELECT k, v / d AS v FROM {_fq(s)}"}))
    union = " UNION ALL ".join(f"SELECT {i} AS src, k, v FROM {_fq(m)}" for i, m in enumerate(MVS, 1))
    fifth = api.json_ok("POST", "/api/v1/managed_mv/mvs", json={
        "catalog": "iceberg", "schema": SCHEMA, "name": FIFTH, "owner": "accept_s1", "team": "data-eng",
        "definition_sql": f"SELECT src, k, v FROM ({union})"})
    grp = api.json_ok("POST", "/api/v1/mv_groups/groups", json={
        "name": f"{P}_grp", "target_mv": fifth["fqn"], "hold_until_fresh": True, "team": "data-eng"})
    return mvs, fifth, grp


def test_four_mvs_then_fifth_in_order(api, trino, wait_until, evidence):
    ev = evidence("S1.3", "TOP1")
    mvs, fifth, grp = _build(api, trino)
    assert sorted(fifth["depends_on"]) == sorted(_fq(m) for m in MVS), fifth["depends_on"]
    plan = api.json_ok("GET", f"/api/v1/mv_groups/groups/{grp['id']}/plan")
    ev.step(f"plan order {plan['order']}")
    assert plan["order"][-1] == _fq(FIFTH) and set(plan["order"][:-1]) == {_fq(m) for m in MVS}, plan
    res = api.json_ok("POST", f"/api/v1/mv_groups/groups/{grp['id']}/refresh")
    ev.step(f"group refresh -> {res}")
    run_id = res.get("run_id") or res.get("dag_run_id")
    assert run_id, res
    done = wait_dag_run(api, wait_until, run_id, timeout=240)
    n = node_map(done)
    ev.step("nodes: " + ", ".join(f"{k.split('.')[-1]}={v['state']}" for k, v in sorted(n.items())))
    assert done["state"] == "succeeded", n
    five = n[_fq(FIFTH)]
    for m in MVS:
        up = n[_fq(m)]
        assert up["state"] == "succeeded"
        assert five["started_at"] >= up["finished_at"], f"{FIFTH} started before {m} finished"
    rows = trino(f"SELECT src, k, v FROM {_fq(FIFTH)} ORDER BY src")["rows"]
    ev.step(f"fifth content {rows}")
    assert [(int(r[0]), int(r[1]), int(r[2])) for r in rows] == [(1, 1, 10), (2, 2, 20), (3, 3, 30), (4, 4, 40)]
    for m in [*MVS, FIFTH]:
        d = api.json_ok("GET", f"/api/v1/managed_mv/mvs/{_fq(m)}")
        assert d["last_refresh"] and d["last_refresh"]["state"] == "succeeded" and d["live_version"] >= 1, d


def test_failed_mv_holds_the_fifth_with_reason(api, trino, wait_until, evidence):
    ev = evidence("S1.3", "TOP1")
    mvs, fifth, grp = _build(api, trino)
    first = api.json_ok("POST", f"/api/v1/mv_groups/groups/{grp['id']}/refresh")
    wait_dag_run(api, wait_until, first["run_id"], timeout=240)
    before = {m: api.json_ok("GET", f"/api/v1/managed_mv/mvs/{_fq(m)}")["live_version"] for m in [*MVS, FIFTH]}
    # new data in every source; source 2 now makes its MV fail (v / d with d = 0)
    for i, s in enumerate(SRC, 1):
        trino(f"INSERT INTO {_fq(s)} VALUES ({i + 100}, {i}, {0 if i == 2 else 1})")
    ev.step("inserted a row into each source; source 2 has d=0 so its MV cannot refresh")
    stale = api.json_ok("GET", f"/api/v1/managed_mv/mvs/{_fq(MVS[0])}/staleness")
    assert stale["stale"] is True, stale
    res = api.json_ok("POST", f"/api/v1/mv_groups/groups/{grp['id']}/refresh")
    done = wait_dag_run(api, wait_until, res["run_id"], timeout=240)
    n = node_map(done)
    ev.step("nodes: " + ", ".join(f"{k.split('.')[-1]}={v['state']}" for k, v in sorted(n.items())))
    assert n[_fq(MVS[1])]["state"] == "failed", n
    assert all(n[_fq(m)]["state"] == "succeeded" for m in (MVS[0], MVS[2], MVS[3])), "healthy MVs still refresh"
    five = n[_fq(FIFTH)]
    assert five["state"] == "held" and five["job_run_id"] is None, five
    reason = five["hold_reason"] or ""
    ev.step(f"fifth held: {reason}")
    assert MVS[1] in reason and "failed" in reason and ("zero" in reason.lower() or "division" in reason.lower()), reason
    status = api.json_ok("GET", f"/api/v1/mv_groups/groups/{grp['id']}/status")
    ev.step(f"group status hold_reason: {status.get('hold_reason')}")
    assert MVS[1] in str(status.get("hold_reason")), status
    # the held fifth keeps serving the previous consistent data
    after = {m: api.json_ok("GET", f"/api/v1/managed_mv/mvs/{_fq(m)}")["live_version"] for m in [*MVS, FIFTH]}
    assert after[FIFTH] == before[FIFTH] and after[MVS[1]] == before[MVS[1]], (before, after)
    assert after[MVS[0]] > before[MVS[0]]
    assert trino(f"SELECT count(*) FROM {_fq(FIFTH)}")["rows"][0][0] == 4
    # fix the source: the group recovers and the fifth now refreshes with everything
    trino(f"UPDATE {_fq(SRC[1])} SET d = 1 WHERE d = 0")
    res2 = api.json_ok("POST", f"/api/v1/mv_groups/groups/{grp['id']}/refresh")
    done2 = wait_dag_run(api, wait_until, res2["run_id"], timeout=240)
    n2 = node_map(done2)
    ev.step("after fix: " + ", ".join(f"{k.split('.')[-1]}={v['state']}" for k, v in sorted(n2.items())))
    assert done2["state"] == "succeeded" and n2[_fq(FIFTH)]["state"] == "succeeded", n2
    assert trino(f"SELECT count(*) FROM {_fq(FIFTH)}")["rows"][0][0] == 8


def test_plan_skips_fresh_with_reason_and_definition_change_regenerates(api, trino, wait_until, evidence):
    ev = evidence("S1.3")
    mvs, fifth, grp = _build(api, trino)
    first = api.json_ok("POST", f"/api/v1/mv_groups/groups/{grp['id']}/refresh")
    wait_dag_run(api, wait_until, first["run_id"], timeout=240)
    trino(f"INSERT INTO {_fq(SRC[2])} VALUES (333, 3, 1)")  # only source 3 changes
    plan = api.json_ok("GET", f"/api/v1/mv_groups/groups/{grp['id']}/plan")
    ev.step(f"plan after one source changed: refresh={[r['mv'].split('.')[-1] for r in plan['refresh']]} skipped={plan['skipped']}")
    assert {r["mv"] for r in plan["refresh"]} == {_fq(MVS[2]), _fq(FIFTH)}, plan
    assert {s["mv"] for s in plan["skipped"]} == {_fq(m) for i, m in enumerate(MVS) if i != 2}
    assert all("fresh" in s["reason"] for s in plan["skipped"]), plan["skipped"]
    res = api.json_ok("POST", f"/api/v1/mv_groups/groups/{grp['id']}/refresh")
    done = wait_dag_run(api, wait_until, res["run_id"], timeout=240)
    n = node_map(done)
    assert n[_fq(MVS[0])]["state"] == "skipped" and n[_fq(MVS[2])]["state"] == "succeeded" and n[_fq(FIFTH)]["state"] == "succeeded", n
    # change the fifth's definition to also read a new MV: the group's DAG edges regenerate
    extra = api.json_ok("POST", "/api/v1/managed_mv/mvs", json={
        "catalog": "iceberg", "schema": SCHEMA, "name": f"{P}_extra", "owner": "accept_s1", "team": "data-eng",
        "definition_sql": f"SELECT k, v FROM {_fq(SRC[0])}"})
    union = " UNION ALL ".join(f"SELECT {i} AS src, k, v FROM {_fq(m)}" for i, m in enumerate([*MVS, f"{P}_extra"], 1))
    api.json_ok("PUT", f"/api/v1/managed_mv/mvs/{fifth['id']}", json={"definition_sql": f"SELECT src, k, v FROM ({union})"})
    def regenerated():
        dag = api.json_ok("GET", f"/api/v1/dags/dags/{grp['dag_id']}")
        return dag if any(e["from"] == extra["fqn"] for e in dag["edges"]) else None
    dag = wait_until(regenerated, timeout=120, interval=3, desc="mv_groups to regenerate the DAG edges (60s sweep)")
    ev.step(f"regenerated DAG has {len(dag['edges'])} edges incl. {extra['fqn']} -> fifth")
    assert {"from": extra["fqn"], "to": fifth["fqn"]} in dag["edges"]
