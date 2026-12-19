"""S1.4 Better import: bring in existing job definitions (SQL files, dbt projects, Airflow DAGs) instead of
rebuilding by hand, and lint SQL on the way in.

Each importer is driven with a realistic input, the proposal is checked (jobs, edges, warnings), it is applied
and the resulting DAG is RUN on the live stack so the imported workflow is proven to execute in order. The
Airflow case also proves uploaded Python is never executed (static AST only).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_s1_support import SCHEMA, drop_tables, items, node_map, purge, wait_dag_run  # noqa: E402

P = "accept_s1_imp"


def _clean(api, trino, *prefixes: str) -> None:
    for p in prefixes:
        purge(api, p)
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    # The dbt imports run as team data-eng. Once data-eng holds any workflow_rbac grant (the Acme
    # scenario grants it iceberg.acme*), imports are checked against its grants, so grant this schema.
    api.json_ok("POST", "/api/v1/workflow_rbac/grants",
                json={"team": "data-eng", "catalog": "iceberg", "schema_name": SCHEMA, "allow_write": True})


def test_sql_files_become_jobs_and_ordered_dag(api, trino, wait_until, evidence):
    ev = evidence("S1.4")
    _clean(api, trino, f"{P}_sql")
    drop_tables(trino, "imp_sql_x", "imp_sql_y", "imp_sql_z")
    files = [
        {"path": f"{P}_sql_a.sql", "sql": f"CREATE TABLE iceberg.{SCHEMA}.imp_sql_x AS SELECT 1 AS k"},
        {"path": f"{P}_sql_b.sql", "sql": f"CREATE TABLE iceberg.{SCHEMA}.imp_sql_y AS SELECT k + 1 AS k FROM iceberg.{SCHEMA}.imp_sql_x"},
        {"path": f"{P}_sql_c.sql", "sql": f"-- depends_on: {P}_sql_b.sql\nCREATE TABLE iceberg.{SCHEMA}.imp_sql_z AS SELECT k + 1 AS k FROM iceberg.{SCHEMA}.imp_sql_y"},
    ]
    pre = api.json_ok("POST", "/api/v1/import_sql/preview", json={"files": files, "source_name": f"{P}_sql"})
    edges = {(e["from"], e["to"], e["source"]) for e in pre["edges"]}
    ev.step(f"preview: {len(pre['jobs'])} jobs, edges {sorted(edges)}")
    assert {j["name"] for j in pre["jobs"]} == {f"{P}_sql_a", f"{P}_sql_b", f"{P}_sql_c"}
    assert (f"{P}_sql_a", f"{P}_sql_b", "inferred") in edges and (f"{P}_sql_b", f"{P}_sql_c", "header") in edges
    applied = api.json_ok("POST", "/api/v1/import_sql/apply", json={"batch_id": pre["batch_id"], "dag_name": f"{P}_sql_dag", "team": "data-eng"})
    ev.step(f"applied: {json.dumps(applied)[:300]}")
    again = api.post("/api/v1/import_sql/apply", json={"batch_id": pre["batch_id"], "dag_name": f"{P}_sql_dag"})
    assert again.status_code == 409, f"re-applying a batch must be a conflict, got {again.status_code}"
    dag = api.json_ok("GET", f"/api/v1/dags/dags/{P}_sql_dag")
    assert len(dag["nodes"]) == 3 and len(dag["edges"]) == 2, dag
    run = api.json_ok("POST", f"/api/v1/dags/dags/{dag['id']}/run", json={})
    done = wait_dag_run(api, wait_until, run["run_id"])
    assert done["state"] == "succeeded", node_map(done)
    assert trino(f"SELECT k FROM iceberg.{SCHEMA}.imp_sql_z")["rows"] == [[3]], "x -> y -> z only works if run in dependency order"


def test_sql_import_cycle_warns_and_drops_edge(api, trino, evidence):
    ev = evidence("S1.4")
    _clean(api, trino, f"{P}_cyc")
    files = [
        {"path": f"{P}_cyc_a.sql", "sql": f"CREATE TABLE iceberg.{SCHEMA}.imp_cyc_x AS SELECT * FROM iceberg.{SCHEMA}.imp_cyc_y"},
        {"path": f"{P}_cyc_b.sql", "sql": f"CREATE TABLE iceberg.{SCHEMA}.imp_cyc_y AS SELECT * FROM iceberg.{SCHEMA}.imp_cyc_x"},
    ]
    pre = api.json_ok("POST", "/api/v1/import_sql/preview", json={"files": files})
    ev.step(f"warnings {pre['warnings']} edges {pre['edges']}")
    assert pre["warnings"] and any("cycle" in w.lower() for w in pre["warnings"]), pre["warnings"]
    assert len(pre["edges"]) <= 1, "the inferred cycle must be broken"


def test_sql_lint_flags_problems_before_run(api, trino, evidence):
    ev = evidence("S1.4")
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    trino(f"CREATE TABLE IF NOT EXISTS iceberg.{SCHEMA}.imp_lint_t AS SELECT 1 AS k")
    res = api.json_ok("POST", "/api/v1/sql_lint/check", json={"statements": [
        f"SELECT * FROM iceberg.{SCHEMA}.imp_lint_missing",
        f"DROP TABLE iceberg.{SCHEMA}.imp_lint_t",
        f"DELETE FROM iceberg.{SCHEMA}.imp_lint_t",
        f"CREATE TABLE iceberg.{SCHEMA}.imp_lint_o AS SELECT k FROM iceberg.{SCHEMA}.imp_lint_t"]})
    by = {}
    for d in res["diagnostics"]:
        by.setdefault(d["idx"], []).append(d)
    ev.step(f"diagnostics {res['diagnostics']}")
    assert any(d["severity"] == "error" and "does not exist" in d["message"] for d in by[0])
    assert any(d["severity"] == "warning" and "DROP" in d["message"] for d in by[1])
    assert any("WHERE" in d["message"].upper() for d in by[2]), by.get(2)
    assert 3 not in by or all(d["severity"] != "error" for d in by[3])
    io = {i["idx"]: i for i in res["io"]}
    assert io[3]["reads"] == [f"iceberg.{SCHEMA}.imp_lint_t"] and io[3]["writes"] == f"iceberg.{SCHEMA}.imp_lint_o"
    assert items(trino(f"SHOW TABLES FROM iceberg.{SCHEMA} LIKE 'imp_lint_o'")["rows"]) == [], "lint must not create tables"
    assert trino(f"SELECT count(*) FROM iceberg.{SCHEMA}.imp_lint_t")["rows"][0][0] == 1, "lint must not run the DROP/DELETE"


def _dbt_manifest(fail_test: bool = False) -> dict:
    def n(rt, name, deps, sql, mat=None, **cfg):
        uid = f"{rt}.accept_s1_proj.{name}"
        d = {"unique_id": uid, "resource_type": rt, "name": name, "package_name": "accept_s1_proj", "database": "iceberg",
             "schema": SCHEMA, "alias": name, "language": "sql", "compiled": True, "compiled_code": sql,
             "config": {"enabled": True, **({"materialized": mat} if mat else {}), **cfg},
             "depends_on": {"nodes": deps, "macros": []}}
        return uid, d
    nodes = dict([
        n("model", f"{P}_dbt_stg", [], 'select nationkey, name, regionkey from "tpch"."tiny"."nation"', "view"),
    ])
    stg = f"model.accept_s1_proj.{P}_dbt_stg"
    nodes.update([n("model", f"{P}_dbt_counts", [stg],
                    f'select regionkey, count(*) as n from "iceberg"."{SCHEMA}"."{P}_dbt_stg" group by 1', "table")])
    cnt = f"model.accept_s1_proj.{P}_dbt_counts"
    bad = "where regionkey >= 0" if fail_test else "where regionkey < 0"  # a dbt test selects the FAILING rows
    nodes.update([n("test", f"{P}_dbt_test_regions", [cnt],
                    f'select regionkey from "iceberg"."{SCHEMA}"."{P}_dbt_counts" {bad}', severity="error")])
    return {"metadata": {"dbt_schema_version": "https://schemas.getdbt.com/dbt/manifest/v12.json", "project_name": "accept_s1_proj"},
            "nodes": nodes, "sources": {}}


def test_dbt_manifest_imports_models_and_tests_in_order(api, trino, wait_until, evidence):
    ev = evidence("S1.4")
    _clean(api, trino, f"{P}_dbt")
    for t in (f"{P}_dbt_stg", f"{P}_dbt_counts"):
        for (r,) in trino(f"SHOW TABLES FROM iceberg.{SCHEMA} LIKE '{t}%'")["rows"]:
            trino(f'DROP VIEW IF EXISTS iceberg.{SCHEMA}."{r}"', check=False)
            trino(f'DROP TABLE IF EXISTS iceberg.{SCHEMA}."{r}"', check=False)
    manifest = _dbt_manifest()
    uncompiled = json.loads(json.dumps(manifest))
    for nd in uncompiled["nodes"].values():
        nd.pop("compiled_code")
        nd["compiled"] = False
    r = api.post("/api/v1/import_dbt/preview", json={"manifest": uncompiled})
    ev.step(f"uncompiled manifest -> {r.status_code} {r.text[:160]}")
    assert r.status_code == 422 and "compile" in r.text.lower()
    pre = api.json_ok("POST", "/api/v1/import_dbt/preview", json={"manifest": manifest, "dag_name": f"{P}_dbt_dag", "team": "data-eng"})
    by_action = {n["name"]: n["action"] for n in pre["nodes"]}
    ev.step(f"preview actions {by_action}; edges {pre['edges']}")
    assert by_action == {f"{P}_dbt_stg": "job", f"{P}_dbt_counts": "mv", f"{P}_dbt_test_regions": "check"}
    assert {(e["from"], e["to"]) for e in pre["edges"]} == {(f"{P}_dbt_stg", f"{P}_dbt_counts"), (f"{P}_dbt_counts", f"{P}_dbt_test_regions")}
    applied = api.json_ok("POST", "/api/v1/import_dbt/apply", json={"manifest": manifest, "dag_name": f"{P}_dbt_dag", "team": "data-eng"})
    ev.step(f"applied: {json.dumps(applied)[:300]}")
    dag = api.json_ok("GET", f"/api/v1/dags/dags/{P}_dbt_dag")
    run = api.json_ok("POST", f"/api/v1/dags/dags/{dag['id']}/run", json={})
    done = wait_dag_run(api, wait_until, run["run_id"], timeout=240)
    ev.step("dag nodes " + ", ".join(f"{k}={v['state']}" for k, v in sorted(node_map(done).items())))
    assert done["state"] == "succeeded", node_map(done)
    assert trino(f"SELECT sum(n) FROM iceberg.{SCHEMA}.{P}_dbt_counts")["rows"][0][0] == 25, "view -> table (MV) chain executed"


def test_dbt_failing_test_fails_its_node(api, trino, wait_until, evidence):
    ev = evidence("S1.4")
    _clean(api, trino, f"{P}_dbtf")
    manifest = _dbt_manifest(fail_test=True)
    name = f"{P}_dbtf_dag"
    # distinct model names so this does not collide with the happy-path import
    raw = json.dumps(manifest).replace(f"{P}_dbt_", f"{P}_dbtf_")
    manifest = json.loads(raw)
    api.json_ok("POST", "/api/v1/import_dbt/apply", json={"manifest": manifest, "dag_name": name, "team": "data-eng"})
    dag = api.json_ok("GET", f"/api/v1/dags/dags/{name}")
    run = api.json_ok("POST", f"/api/v1/dags/dags/{dag['id']}/run", json={})
    done = wait_dag_run(api, wait_until, run["run_id"], timeout=240)
    n = node_map(done)
    ev.step("dag nodes " + ", ".join(f"{k}={v['state']}" for k, v in sorted(n.items())))
    test_node = next(v for k, v in n.items() if "test" in k)
    assert test_node["state"] == "failed" and done["state"] == "failed", n
    assert n[next(k for k in n if k.endswith("counts"))]["state"] == "succeeded"


AIRFLOW_DAG = '''
import os
from airflow import DAG
from airflow.operators.python import PythonOperator
from airflow.providers.common.sql.operators.sql import SQLExecuteQueryOperator

os.system("touch /tmp/accept_s1_airflow_import_executed")

with DAG(dag_id="accept_s1_imp_air", schedule="0 3 * * *", start_date=None) as dag:
    a = SQLExecuteQueryOperator(task_id="load_a", conn_id="trino", sql="CREATE TABLE iceberg.accept_s1.imp_air_a AS SELECT 1 AS k, '{{ ds }}' AS d")
    b = SQLExecuteQueryOperator(task_id="load_b", conn_id="trino", sql="CREATE TABLE iceberg.accept_s1.imp_air_b AS SELECT 2 AS k")
    c = SQLExecuteQueryOperator(task_id="combine", conn_id="trino", sql="CREATE TABLE iceberg.accept_s1.imp_air_c AS SELECT k FROM iceberg.accept_s1.imp_air_a UNION ALL SELECT k FROM iceberg.accept_s1.imp_air_b")
    p = PythonOperator(task_id="notify", python_callable=lambda: 1)
    [a, b] >> c >> p
'''


def test_airflow_dag_import_builds_jobs_dag_and_schedule(api, trino, wait_until, evidence):
    ev = evidence("S1.4")
    _clean(api, trino, "accept_s1_imp_air")
    drop_tables(trino, "imp_air_a", "imp_air_b", "imp_air_c")
    base = str(api.client.base_url)
    r = httpx.post(f"{base}/api/v1/import_airflow/preview", headers={"X-Console-User": "admin"},
                   files=[("files", ("accept_s1_imp_air.py", AIRFLOW_DAG.encode(), "text/x-python"))], timeout=60)
    ev.step(f"preview -> {r.status_code}")
    pre = r.json()
    assert r.status_code == 200 and pre["summary"]["jobs"] == 4 and pre["summary"]["edges"] == 3 and pre["summary"]["stubs"] == 1, pre.get("summary")
    d = pre["dags"][0]
    assert d["cron"] == "0 3 * * *"
    assert {(e["from"], e["to"]) for e in d["edges"]} == {("load_a", "combine"), ("load_b", "combine"), ("combine", "notify")}
    stub = next(j for j in d["jobs"] if j["task_id"] == "notify")
    assert stub["stub"] and any("PythonOperator" in w for w in stub["warnings"])
    # uploaded code must never run: the module-level os.system(...) must leave nothing in the API container
    from conftest import _compose  # noqa: PLC0415
    cp = _compose("exec", "-T", "api", "ls", "/tmp/accept_s1_airflow_import_executed")
    ev.step(f"side-effect file present in api container: {cp.returncode == 0}")
    assert cp.returncode != 0, "importing an Airflow file executed its code"
    applied = api.json_ok("POST", "/api/v1/import_airflow/apply", json=pre)
    ev.step(f"applied: {json.dumps(applied)[:300]}")
    dag = api.json_ok("GET", "/api/v1/dags/dags/accept_s1_imp_air")
    assert len(dag["nodes"]) == 4 and len(dag["edges"]) == 3
    sch = [s for s in items(api.json_ok("GET", "/api/v1/schedules/schedules")) if s["target_id"] == dag["id"]]
    ev.step(f"schedules for the imported DAG: {[(s['cron'], s['enabled']) for s in sch]}")
    assert sch and sch[0]["cron"] == "0 3 * * *"
    run = api.json_ok("POST", f"/api/v1/dags/dags/{dag['id']}/run", json={})
    done = wait_dag_run(api, wait_until, run["run_id"])
    assert done["state"] == "succeeded", node_map(done)
    assert sorted(r[0] for r in trino(f"SELECT k FROM iceberg.{SCHEMA}.imp_air_c")["rows"]) == [1, 2]
    for s in sch:
        api.delete(f"/api/v1/schedules/schedules/{s['id']}")
