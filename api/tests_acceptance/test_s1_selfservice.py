"""S1.6 Self-service workflows: once a source is added, other teams build and run their own workflows without
platform tickets.

One platform admin step (team, members, bootstrap = schema + write grant) and then everything is done as team
members through the API: build and run a job in the team schema, instantiate a template, set up Iceberg
maintenance, get lint warnings, while the guard rails hold (viewer cannot edit or run, writes outside the grants
are refused with a clear message, non-members are kept out, retention below 7d needs an admin).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_s1_support import SCHEMA, items, job_body, purge, wait_job_run  # noqa: E402

P = "accept_s1_ss"
TEAM = "accept_s1_selfsvc"
TEAM_SCHEMA = f"team_{TEAM}"
EDITOR, VIEWER, OUTSIDER = "accept_s1_alice", "accept_s1_vera", "accept_s1_mallory"


def _setup_team(api, trino):
    purge(api, P)
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    teams = items(api.json_ok("GET", "/api/v1/teams"))
    if not any(t["name"] == TEAM for t in teams):
        api.json_ok("POST", "/api/v1/teams", json={"name": TEAM, "cost_center": "ACCEPT-S1"})
    for user, role in ((EDITOR, "editor"), (VIEWER, "viewer")):
        api.json_ok("POST", "/api/v1/teams/members", json={"team": TEAM, "user_name": user, "role": role})
    boot = api.json_ok("POST", f"/api/v1/workflow_rbac/teams/{TEAM}/bootstrap")
    return boot


def test_team_builds_and_runs_own_job_without_platform_help(api, trino, wait_until, evidence):
    ev = evidence("S1.6")
    boot = _setup_team(api, trino)
    ev.step(f"admin bootstrap: {boot['schema']} + grant {boot['grant']}")
    assert boot["schema"] == TEAM_SCHEMA and boot["grant"]["allow_write"] is True
    # from here on, only the team's editor acts
    body = job_body(f"{P}_load", [
        f"CREATE TABLE IF NOT EXISTS iceberg.{TEAM_SCHEMA}.ss_nations (k bigint, name varchar)",
        f"DELETE FROM iceberg.{TEAM_SCHEMA}.ss_nations",
        f"INSERT INTO iceberg.{TEAM_SCHEMA}.ss_nations SELECT nationkey, name FROM tpch.tiny.nation"], team=TEAM)
    job = api.json_ok("POST", "/api/v1/jobs/jobs", json=body, user=EDITOR)
    assert job["team"] == TEAM and job["owner"] == EDITOR
    rid = api.json_ok("POST", f"/api/v1/jobs/jobs/{job['id']}/run", json={}, user=EDITOR)["run_id"]
    run = wait_job_run(api, wait_until, rid)
    ev.step(f"editor ran the job: {run['state']} outputs={run.get('outputs')}")
    assert run["state"] == "succeeded" and run["run_as"] == EDITOR
    assert trino(f"SELECT count(*) FROM iceberg.{TEAM_SCHEMA}.ss_nations")["rows"][0][0] == 25
    # editing the job (new version) is also self-service, and PUT returns lint warnings
    upd = api.json_ok("PUT", f"/api/v1/jobs/jobs/{job['id']}", user=EDITOR, json={"statements": [
        {"kind": "sql", "sql": f"DELETE FROM iceberg.{TEAM_SCHEMA}.ss_nations"},
        {"kind": "sql", "sql": f"SELECT * FROM iceberg.{TEAM_SCHEMA}.ss_missing_table"}]})
    ev.step(f"PUT version {upd['version']} warnings: {upd['warnings']}")
    assert upd["version"] == 2
    msgs = " ".join(str(w) for w in upd["warnings"])
    assert upd["warnings"] and ("WHERE" in msgs.upper() or "does not exist" in msgs), upd["warnings"]


def test_guard_rails_viewer_outsider_and_ungranted_schema(api, trino, evidence):
    ev = evidence("S1.6")
    _setup_team(api, trino)
    job = api.json_ok("POST", "/api/v1/jobs/jobs", json=job_body(f"{P}_guard", ["SELECT 1"], team=TEAM), user=EDITOR)
    # viewer: can see, cannot create / edit / run
    assert api.get(f"/api/v1/jobs/jobs/{job['id']}", user=VIEWER).status_code == 200
    codes = {
        "viewer create": api.post("/api/v1/jobs/jobs", json=job_body(f"{P}_guard_v", ["SELECT 1"], team=TEAM), user=VIEWER).status_code,
        "viewer edit": api.put(f"/api/v1/jobs/jobs/{job['id']}", json={"statements": [{"kind": "sql", "sql": "SELECT 2"}]}, user=VIEWER).status_code,
        "viewer run": api.post(f"/api/v1/jobs/jobs/{job['id']}/run", json={}, user=VIEWER).status_code,
        "outsider edit": api.put(f"/api/v1/jobs/jobs/{job['id']}", json={"statements": [{"kind": "sql", "sql": "SELECT 2"}]}, user=OUTSIDER).status_code,
        "outsider run": api.post(f"/api/v1/jobs/jobs/{job['id']}/run", json={}, user=OUTSIDER).status_code,
    }
    ev.step(f"status codes {codes}")
    assert set(codes.values()) == {403}, codes
    # editor writing outside the team's grants is refused with a message naming the grant
    r = api.post("/api/v1/jobs/jobs", user=EDITOR, json=job_body(
        f"{P}_guard_bad", [f"CREATE TABLE iceberg.{SCHEMA}.ss_stolen AS SELECT 1 AS k"], team=TEAM))
    ev.step(f"ungranted write: {r.status_code} {r.text[:300]}")
    assert r.status_code == 422 and "grant" in r.text and f"{SCHEMA}" in r.text, r.text
    chk = api.json_ok("POST", "/api/v1/workflow_rbac/check-writes", json={
        "team": TEAM, "statements": [{"kind": "sql", "sql": f"INSERT INTO iceberg.{TEAM_SCHEMA}.x SELECT 1"},
                                     {"kind": "sql", "sql": f"INSERT INTO iceberg.{SCHEMA}.x SELECT 1"}]})
    assert chk["ok"] is False and len(chk["violations"]) == 1 and chk["violations"][0]["statement"] == 1, chk
    # a non-admin cannot hand out grants
    assert api.post("/api/v1/workflow_rbac/grants", user=EDITOR, json={"team": TEAM, "catalog": "iceberg", "schema_name": SCHEMA}).status_code == 403


def test_import_respects_team_write_grants(api, trino, evidence):
    """The SQL importer must apply the same write-grant guard as the jobs API (team has no grant on accept_s1)."""
    ev = evidence("S1.6")
    _setup_team(api, trino)
    files = [{"path": f"{P}_imp_a.sql", "sql": f"CREATE TABLE iceberg.{SCHEMA}.ss_imp_x AS SELECT 1 AS k"}]
    pre = api.json_ok("POST", "/api/v1/import_sql/preview", json={"files": files}, user=EDITOR)
    r = api.post("/api/v1/import_sql/apply", user=EDITOR, json={"batch_id": pre["batch_id"], "team": TEAM, "dag_name": f"{P}_imp_dag"})
    ev.step(f"import_sql apply as {EDITOR} team {TEAM} writing iceberg.{SCHEMA}: {r.status_code} {r.text[:240]}")
    assert r.status_code == 422 and "grant" in r.text, (
        f"import_sql created a job writing outside the team's grants (expected 422 like POST /jobs and import_airflow), got {r.status_code}")


def test_template_instantiate_builds_team_job(api, trino, wait_until, evidence):
    ev = evidence("S1.6")
    _setup_team(api, trino)
    tpls = items(api.json_ok("GET", "/api/v1/workflow_templates/templates"))
    assert len(tpls) >= 5, [t["id"] for t in tpls]
    trino(f"DROP TABLE IF EXISTS iceberg.{TEAM_SCHEMA}.ss_by_region")
    trino(f"CREATE TABLE IF NOT EXISTS iceberg.{TEAM_SCHEMA}.ss_nation_src AS SELECT * FROM tpch.tiny.nation")
    params = {"source": f"iceberg.{TEAM_SCHEMA}.ss_nation_src", "target": f"iceberg.{TEAM_SCHEMA}.ss_by_region",
              "group_by": "regionkey", "value": "nationkey"}
    prev = api.json_ok("POST", "/api/v1/workflow_templates/templates/ctas_aggregate/preview", json={"params": params}, user=EDITOR)
    ev.step(f"template preview: {prev}")
    assert "ss_by_region" in str(prev) and "GROUP BY regionkey" in str(prev)
    bad = api.post("/api/v1/workflow_templates/templates/ctas_aggregate/preview", user=EDITOR,
                   json={"params": {**params, "group_by": "regionkey; DROP TABLE x"}})
    assert bad.status_code == 422, bad.text
    missing = api.post("/api/v1/workflow_templates/templates/ctas_aggregate/preview", user=EDITOR,
                       json={"params": {**params, "source": f"iceberg.{TEAM_SCHEMA}.no_such_table"}})
    assert missing.status_code == 422, "table params must exist"
    inst = api.json_ok("POST", "/api/v1/workflow_templates/templates/ctas_aggregate/instantiate", user=EDITOR,
                       json={"params": params, "name": f"{P}_tpl_job", "team": TEAM})
    ev.step(f"instantiated: {str(inst)[:300]}")
    job = api.json_ok("GET", f"/api/v1/jobs/jobs/{P}_tpl_job", user=EDITOR)
    assert job["template_id"] == "ctas_aggregate" and job["team"] == TEAM
    rid = api.json_ok("POST", f"/api/v1/jobs/jobs/{job['id']}/run", json={}, user=EDITOR)["run_id"]
    assert wait_job_run(api, wait_until, rid)["state"] == "succeeded"
    assert trino(f"SELECT sum(row_count) FROM iceberg.{TEAM_SCHEMA}.ss_by_region")["rows"][0][0] == 25


def test_team_sets_up_iceberg_maintenance(api, trino, wait_until, evidence):
    ev = evidence("S1.6")
    _setup_team(api, trino)
    table = f"iceberg.{TEAM_SCHEMA}.ss_maint"
    trino(f"CREATE TABLE IF NOT EXISTS {table} AS SELECT * FROM tpch.tiny.region")
    for p in items(api.json_ok("GET", "/api/v1/iceberg_maintenance/policies", params={"table": table})):
        api.delete(f"/api/v1/iceberg_maintenance/policies/{p['id']}")
    short = api.post("/api/v1/iceberg_maintenance/policies", user=EDITOR, json={"table_fqn": table, "optimize_cron": "0 2 * * *", "retention_days": 1})
    ev.step(f"retention 1d as non-admin: {short.status_code} {short.text[:160]}")
    assert short.status_code in (403, 422), short.text
    pol = api.json_ok("POST", "/api/v1/iceberg_maintenance/policies", user=EDITOR, json={
        "table_fqn": table, "optimize_cron": "0 2 * * *", "expire_cron": "30 2 * * *", "retention_days": 7})
    ev.step(f"policy: {str(pol)[:300]}")
    assert pol["job_ids"], "a maintenance job must be generated"
    sch = [s for s in items(api.json_ok("GET", "/api/v1/schedules/schedules")) if s["target_id"] in set(map(str, pol["job_ids"]) if isinstance(pol["job_ids"], list) else pol["job_ids"].values())]
    assert sch and all(s["enabled"] for s in sch), sch
    # run the generated optimize job right now and see the stored result counts
    jid = pol["job_ids"][0] if isinstance(pol["job_ids"], list) else next(iter(pol["job_ids"].values()))
    rid = api.json_ok("POST", f"/api/v1/jobs/jobs/{jid}/run", json={}, user=EDITOR)["run_id"]
    assert wait_job_run(api, wait_until, rid)["state"] == "succeeded"
    res = wait_until(lambda: items(api.json_ok("GET", "/api/v1/iceberg_maintenance/results", params={"table": table})) or None,
                     timeout=60, interval=3, desc="maintenance result to be stored")
    ev.step(f"result: {str(res[0])[:300]}")
    api.delete(f"/api/v1/iceberg_maintenance/policies/{pol['id']}")
