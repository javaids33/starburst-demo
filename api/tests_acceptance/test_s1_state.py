"""S1.5 Workflow state that lives with the data, not on one cluster: versioned workflow definitions and run
history in Iceberg (iceberg.console_meta), any cluster can load them, step back and forth through history.

Proves: a job edit is mirrored as a new version row in Iceberg, history answers AS OF a past timestamp with the old
definition (Iceberg snapshot time travel), runs are mirrored, restore creates a new local version from an old one,
import rebuilds a deleted workflow from Iceberg with an identical content hash, and a promotion bundle holds the
definitions by name (portable across clusters) with verifiable checksums.
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
import time
import uuid
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_s1_support import SCHEMA, job_body, purge, wait_job_run  # noqa: E402

P = "accept_s1_state"
DEF = "iceberg.console_meta.workflow_definitions"


def _versions(trino, name):
    rows = trino(f"SELECT version, content_hash, cluster_id, json_extract_scalar(definition_json, '$.statements[0].sql') "
                 f"FROM {DEF} WHERE workflow_id = '{name}' AND workflow_type = 'job' ORDER BY version")["rows"]
    return [{"version": int(r[0]), "hash": r[1], "cluster": r[2], "sql": r[3]} for r in rows]


def test_history_in_iceberg_time_travel_restore_and_import(api, trino, wait_until, evidence):
    ev = evidence("S1.5")
    purge(api, P)
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    name = f"{P}_job_{uuid.uuid4().hex[:6]}"  # unique: other sections import/export whole-cluster bundles
    v1_sql, v2_sql = "SELECT 'version one' AS v", "SELECT 'version two' AS v"
    job = api.json_ok("POST", "/api/v1/jobs/jobs", json=job_body(name, [v1_sql]))
    got = wait_until(lambda: (v := _versions(trino, name)) and v, timeout=90, interval=3,
                     desc="v1 to be mirrored to iceberg.console_meta.workflow_definitions")
    ev.step(f"v1 mirrored in Iceberg: {got}")
    assert got[0]["version"] == 1 and got[0]["sql"] == v1_sql and got[0]["cluster"] == "dev"
    mid = trino("SELECT CAST(current_timestamp AS varchar)")["rows"][0][0]  # Trino's clock, between v1 and v2
    ev.step(f"timestamp between v1 and v2 (Trino clock): {mid}")
    time.sleep(3)
    api.json_ok("PUT", f"/api/v1/jobs/jobs/{job['id']}", json={"statements": [{"kind": "sql", "sql": v2_sql}]})
    got = wait_until(lambda: len(v := _versions(trino, name)) == 2 and v, timeout=90, interval=3, desc="v2 to be mirrored")
    assert [g["sql"] for g in got] == [v1_sql, v2_sql] and got[0]["hash"] != got[1]["hash"], got
    ev.step("v2 mirrored; hashes differ")
    # run history lives there too
    rid = api.json_ok("POST", f"/api/v1/jobs/jobs/{job['id']}/run", json={})["run_id"]
    assert wait_job_run(api, wait_until, rid)["state"] == "succeeded"
    runs = wait_until(lambda: trino(f"SELECT run_id, state, version FROM iceberg.console_meta.workflow_runs WHERE run_id = '{rid}'")["rows"],
                      timeout=90, interval=3, desc="run mirrored to iceberg.console_meta.workflow_runs")
    ev.step(f"run row in Iceberg: {runs}")
    assert runs[0][1] == "succeeded" and int(runs[0][2]) == 2
    # step back: history AS OF the earlier timestamp is v1 only; now is v1+v2
    as_of_iso = mid.replace(" UTC", "").replace(" ", "T")
    old = api.json_ok("GET", f"/api/v1/workflow_state_iceberg/history/{name}", params={"as_of": mid.replace(" UTC", "Z").replace(" ", "T") if "UTC" in mid else as_of_iso})
    cur = api.json_ok("GET", f"/api/v1/workflow_state_iceberg/history/{name}")
    ev.step(f"history as_of {mid}: versions {[i['version'] for i in old['items']]}; now {[i['version'] for i in cur['items']]}")
    assert [i["version"] for i in old["items"]] == [1], old
    assert old["items"][0]["definition"]["statements"][0]["sql"] == v1_sql
    # >= : a parallel promotion test may apply a whole-cluster bundle that adds a version of our job
    assert {1, 2} <= {i["version"] for i in cur["items"]}
    # step forward/back for real: restore v1 as a new local version 3
    before_v = api.json_ok("GET", f"/api/v1/jobs/jobs/{job['id']}")["current_version"]
    res = api.json_ok("POST", "/api/v1/workflow_state_iceberg/restore", json={"workflow_id": name, "version": 1})
    ev.step(f"restore -> {res}")
    assert res["new_version"] == before_v + 1 and res["restored_version"] == 1
    j = api.json_ok("GET", f"/api/v1/jobs/jobs/{job['id']}")
    assert j["current_version"] == res["new_version"] and j["statements"][0]["sql"] == v1_sql
    assert api.json_ok("GET", f"/api/v1/jobs/jobs/{job['id']}/versions/2")["statements"][0]["sql"] == v2_sql, "history kept"
    # "any cluster can run it": wipe the workflow locally and rebuild it from Iceberg alone
    wait_until(lambda: len(_versions(trino, name)) >= res["new_version"], timeout=90, interval=3, desc="restored version mirrored")
    hash_before = _versions(trino, name)[-1]["hash"]
    api.json_ok("DELETE", f"/api/v1/jobs/jobs/{job['id']}")
    assert api.get(f"/api/v1/jobs/jobs/{name}").status_code == 404
    imp = api.json_ok("POST", "/api/v1/workflow_state_iceberg/import")
    ev.step(f"import: created={[c['workflow_id'] for c in imp['created']][:5]} errors={imp['errors'][:2]}")
    assert any(c["workflow_id"] == name for c in imp["created"]), imp
    back = api.json_ok("GET", f"/api/v1/jobs/jobs/{name}")
    assert back["statements"][0]["sql"] == v1_sql
    again = api.json_ok("POST", "/api/v1/workflow_state_iceberg/import")
    assert any(c["workflow_id"] == name for c in again["skipped"]), "second import must be a no-op"
    assert not any(c["workflow_id"] == name for c in again["created"] + again["updated"])
    ev.step("second import skipped the workflow (identical content hash), no duplicates")
    rows = _versions(trino, name)
    assert len({r["version"] for r in rows}) == len(rows), f"duplicate version rows in Iceberg: {rows}"
    assert hash_before in {r["hash"] for r in rows}


def test_bundle_export_carries_definitions_by_name_with_checksums(api, trino, evidence):
    ev = evidence("S1.5")
    purge(api, P + "_b")
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    a = api.json_ok("POST", "/api/v1/jobs/jobs", json=job_body(f"{P}_b_a", ["SELECT 1"]))
    b = api.json_ok("POST", "/api/v1/jobs/jobs", json=job_body(f"{P}_b_b", ["SELECT 2"]))
    api.json_ok("POST", "/api/v1/dags/dags", json={"name": f"{P}_b_dag", "nodes": [
        {"key": "a", "job_id": a["id"]}, {"key": "b", "job_id": b["id"]}], "edges": [{"from": "a", "to": "b"}]})
    exp = api.json_ok("POST", "/api/v1/bundle_export/exports", json={"catalogs": ["iceberg"], "schemas": [f"iceberg.{SCHEMA}"], "providers": ["jobs", "dags", "schemas"]})
    paths = {f["path"] for f in exp["files"]}
    ev.step(f"export {exp['id']}: {len(exp['files'])} files")
    assert {f"jobs/{P}_b_a.yaml", f"jobs/{P}_b_b.yaml", f"dags/{P}_b_dag.yaml"} <= paths
    ver = api.json_ok("GET", f"/api/v1/bundle_export/exports/{exp['id']}/verify")
    assert ver["ok"] and not ver["errors"], ver
    dl = api.get(f"/api/v1/bundle_export/exports/{exp['id']}/download")
    assert dl.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(dl.content))
    manifest = json.loads(z.read("manifest.json"))
    for f in manifest["files"]:
        assert hashlib.sha256(z.read(f["path"])).hexdigest() == f["sha256"], f["path"]
    dag_yaml = z.read(f"dags/{P}_b_dag.yaml").decode()
    ev.step("dag yaml:\n" + dag_yaml)
    assert f"{P}_b_a" in dag_yaml and f"{P}_b_b" in dag_yaml, "nodes reference jobs by name"
    assert a["id"] not in dag_yaml, "cluster-local job ids must not leak into a portable definition"
    again = api.json_ok("POST", "/api/v1/bundle_export/exports", json={"catalogs": ["iceberg"], "schemas": [f"iceberg.{SCHEMA}"], "providers": ["jobs", "dags", "schemas"]})
    f1 = {f["path"]: f["sha256"] for f in exp["files"]}
    f2 = {f["path"]: f["sha256"] for f in again["files"]}
    same = {p for p in f1 if f1[p] == f2.get(p)}
    assert same >= {f"jobs/{P}_b_a.yaml", f"dags/{P}_b_dag.yaml"}, "exports of an unchanged workflow must be byte-identical"
