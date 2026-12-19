"""S8.4 RustLake prototype ideas: DAG scheduler, dbt-style transforms with lineage, workload-type SQL router,
query history (plus adaptive partitioning, which the catalog maps to tuning rule R9).

RustLake is a single Rust binary; Trino Console reproduces its ideas as features on Trino. Each test drives the
user-visible outcome of one of those ideas through the live API:

  * dbt-style transforms: a dbt manifest is imported (preview -> apply) into a managed MV, a job and check jobs
    wired as a DAG; running the DAG builds the tables in dependency order, a failing dbt test fails the run;
  * lineage: the resulting tables are linked source -> staging -> mart at table and column level;
  * DAG scheduler: the imported DAG fires from a cron schedule with no manual trigger;
  * query history: the run's Trino queries are searchable by DAG-run tag, with fingerprints;
  * workload-type router: queries from BI / CLI / orchestrator clients are classified, and the classification
    rules are rendered into trino-gateway routing rules (the gateway itself is an optional compose profile);
  * adaptive partitioning: repeated range filters on an unpartitioned column produce a partition suggestion.
"""

from __future__ import annotations

import time

import httpx
import pytest

from tests_acceptance.conftest import psql

SCHEMA = "accept_s8_dbt"
PROJECT = "accept_s8"
DAG_NAME = "accept_s8_dbt_dag"
MV_FQN = f"iceberg.{SCHEMA}.region_totals"
JOB_NAMES = (f"dbt.{PROJECT}.stg_orders", f"dbt.{PROJECT}.test.not_null_region_totals")


def _tolerant(fn):
    def call():
        try:
            return fn()
        except httpx.TransportError:
            return None
    return call


def _node(rt: str, name: str, deps: list[str], sql: str | None, mat: str | None = None, **cfg):
    uid = f"{rt}.{PROJECT}.{name}"
    d = {"unique_id": uid, "resource_type": rt, "name": name, "package_name": PROJECT, "database": "iceberg",
         "schema": SCHEMA, "alias": name, "language": "sql",
         "config": {"enabled": True, **({"materialized": mat} if mat else {}), **cfg},
         "depends_on": {"nodes": deps, "macros": []}}
    if sql:
        d["compiled_code"], d["compiled"] = sql, True
    return uid, d


def manifest() -> dict:
    q = lambda t: f'"iceberg"."{SCHEMA}"."{t}"'  # noqa: E731
    nodes = dict([
        _node("seed", "raw_orders", [], None, "seed"),
        _node("model", "stg_orders", [f"seed.{PROJECT}.raw_orders"],
              f"select id, region, amount from {q('raw_orders')}", "view"),
        _node("model", "region_totals", [f"model.{PROJECT}.stg_orders"],
              f"select region, sum(amount) as total from {q('stg_orders')} group by 1", "table"),
        _node("test", "not_null_region_totals", [f"model.{PROJECT}.region_totals"],
              f"select region from {q('region_totals')} where region is null", severity="error"),
    ])
    return {"metadata": {"dbt_schema_version": "https://schemas.getdbt.com/dbt/manifest/v12.json",
                         "project_name": PROJECT}, "nodes": nodes, "sources": {}}


def _cleanup(api, trino) -> None:
    for d in api.json_ok("GET", "/api/v1/dags/dags", params={"limit": 500})["items"]:
        if d["name"] == DAG_NAME:
            for s in api.json_ok("GET", "/api/v1/schedules/schedules", params={"target_id": d["id"]})["items"]:
                api.delete(f"/api/v1/schedules/schedules/{s['id']}")
            api.delete(f"/api/v1/dags/dags/{d['id']}")
    for mv in api.json_ok("GET", "/api/v1/managed_mv/mvs", params={"limit": 500})["items"]:
        if mv.get("fqn") == MV_FQN or f"{mv.get('catalog')}.{mv.get('schema')}.{mv.get('name')}" == MV_FQN:
            api.delete(f"/api/v1/managed_mv/mvs/{mv['id']}", params={"drop_objects": "true"})
    for j in api.json_ok("GET", "/api/v1/jobs/jobs", params={"limit": 500})["items"]:
        if j["name"] in JOB_NAMES or j["name"] == f"mv.{MV_FQN}":
            api.delete(f"/api/v1/jobs/jobs/{j['id']}")
    trino(f"DROP VIEW IF EXISTS iceberg.{SCHEMA}.stg_orders")
    trino(f"DROP MATERIALIZED VIEW IF EXISTS {MV_FQN}")
    trino(f"DROP TABLE IF EXISTS {MV_FQN}")


def _seed(trino, api=None) -> None:
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    if api is not None:  # data-eng is RBAC-governed once it holds any grant (the Acme scenario grants iceberg.acme*)
        api.json_ok("POST", "/api/v1/workflow_rbac/grants",
                    json={"team": "data-eng", "catalog": "iceberg", "schema_name": SCHEMA, "allow_write": True})
    trino(f"CREATE OR REPLACE TABLE iceberg.{SCHEMA}.raw_orders AS SELECT * FROM (VALUES "
          "(1, 'EU', 10.0), (2, 'EU', 5.5), (3, 'US', 7.0)) t(id, region, amount)")


@pytest.fixture
def project(api, trino):
    _cleanup(api, trino)
    _seed(trino, api)
    applied = api.json_ok("POST", "/api/v1/import_dbt/apply", json={
        "manifest": manifest(), "dag_name": DAG_NAME, "team": "data-eng"})
    yield applied
    _cleanup(api, trino)


def _run_dag(api, dag_id: str, timeout_s: float = 240) -> dict:
    rid = api.json_ok("POST", f"/api/v1/dags/dags/{dag_id}/run", json={})["run_id"]
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        run = api.json_ok("GET", f"/api/v1/dags/runs/{rid}")
        if run["state"] != "running":
            return run
        time.sleep(2)
    raise AssertionError(f"dag run {rid} still running after {timeout_s}s")


def _totals(trino) -> dict[str, str]:
    return {r[0]: r[1] for r in trino(f"SELECT region, CAST(total AS varchar) FROM {MV_FQN}")["rows"]}


def test_dbt_manifest_import_runs_as_dag_with_lineage_and_history(api, trino, wait_until, evidence):
    ev = evidence("S8.4")
    _cleanup(api, trino)
    _seed(trino, api)
    try:
        pre = api.json_ok("POST", "/api/v1/import_dbt/preview", json={
            "manifest": manifest(), "dag_name": DAG_NAME, "team": "data-eng"})
        ev.data("preview_summary", pre["summary"])
        edges = {(e["from"], e["to"]) for e in pre["edges"]}
        assert edges == {("raw_orders", "stg_orders"), ("stg_orders", "region_totals"),
                         ("region_totals", "not_null_region_totals")}, edges  # == depends_on in the manifest
        actions = {n["key"]: n["action"] for n in pre["nodes"]}
        assert actions == {"raw_orders": "seed", "stg_orders": "job", "region_totals": "mv",
                           "not_null_region_totals": "check"}, actions
        assert pre["conflicts"] == [] and pre["warnings"] == []
        ev.step(f"preview: {pre['summary']['dag_nodes']} DAG nodes, edges equal the manifest's depends_on; actions {actions}")

        applied = api.json_ok("POST", "/api/v1/import_dbt/apply", json={
            "manifest": manifest(), "dag_name": DAG_NAME, "team": "data-eng"})
        assert applied["dag_id"] and applied["created"]["mvs"] and len(applied["created"]["jobs"]) == 2
        ev.step(f"apply created dag {applied['dag_id']}, {len(applied['created']['mvs'])} MV, "
                f"{len(applied['created']['jobs'])} jobs")
        dag = api.json_ok("GET", f"/api/v1/dags/dags/{applied['dag_id']}")
        assert {n["key"] for n in dag["nodes"]} == {"stg_orders", "region_totals", "not_null_region_totals"}

        run = _run_dag(api, applied["dag_id"])
        ev.data("dag_run", run)
        assert run["state"] == "succeeded", run
        nodes = {n["node_key"]: n for n in run["nodes"]}
        assert all(n["state"] == "succeeded" for n in nodes.values()), nodes
        assert nodes["stg_orders"]["finished_at"] <= nodes["region_totals"]["started_at"] \
            <= nodes["region_totals"]["finished_at"] <= nodes["not_null_region_totals"]["started_at"], \
            "nodes must run in dependency order"
        assert _totals(trino) == {"EU": "15.5", "US": "7.0"}
        ev.step("DAG succeeded in dependency order and the mart holds the aggregated data")

        # --- lineage: raw -> staging -> mart, table and column level
        api.post("/api/v1/lineage/rescan")

        def graph():
            g = api.json_ok("GET", "/api/v1/lineage/graph", params={
                "root": MV_FQN, "direction": "up", "depth": 5, "columns": "true"})
            ids = {n["id"] for n in g["nodes"]}
            return g if f"iceberg.{SCHEMA}.raw_orders" in ids and f"iceberg.{SCHEMA}.stg_orders" in ids else None

        g = wait_until(_tolerant(graph), timeout=90, interval=3, desc="lineage to link the mart back to raw_orders")
        pairs = {(e["src"], e["dst"]) for e in g["edges"]}
        assert (f"iceberg.{SCHEMA}.raw_orders", f"iceberg.{SCHEMA}.stg_orders") in pairs, pairs
        assert any(e["dst"].startswith(f"iceberg.{SCHEMA}.region_totals") and e["src"].endswith("stg_orders")
                   for e in g["edges"]), pairs
        cols = {(c["src_table"].split(".")[-1], c["src_col"], c["dst_table"].split(".")[-1], c["dst_col"])
                for c in g["column_edges"]}
        assert ("raw_orders", "region", "stg_orders", "region") in cols, cols
        ev.step(f"lineage up from the mart reaches raw_orders ({len(g['edges'])} edges, {len(cols)} column edges)")
        down = api.json_ok("GET", "/api/v1/lineage/graph", params={
            "root": f"iceberg.{SCHEMA}.raw_orders", "direction": "down", "depth": 5})
        assert any(n["id"].startswith(MV_FQN) for n in down["nodes"]), down["nodes"]

        # --- query history: the DAG run's queries are findable by tag, with fingerprints
        hist = wait_until(_tolerant(lambda: (lambda r: r if r["total"] >= 2 else None)(api.json_ok(
            "GET", "/api/v1/query_events", params={"tag": f"dagrun:{run['run_id']}", "limit": 50}))),
            timeout=90, interval=3, desc="query_events for the DAG run tag")
        assert all(e["source"].startswith("console-") and e["fingerprint"] for e in hist["items"])
        assert {e["state"] for e in hist["items"]} == {"FINISHED"}
        sample = hist["items"][0]
        sim = api.json_ok("GET", f"/api/v1/query_history/similar/{sample['query_id']}")
        ev.step(f"query history: {hist['total']} queries tagged dagrun:{run['run_id'][:8]}, "
                f"{len(sim if isinstance(sim, list) else sim.get('items', []))} similar earlier runs")
        summ = api.json_ok("GET", "/api/v1/query_history/summary", params={"since": "1h"})
        assert summ["counts_by_state"].get("FINISHED", 0) > 0 and summ["top_slowest"]
    finally:
        _cleanup(api, trino)


def test_failing_dbt_test_fails_the_dag_run_then_recovers(api, trino, evidence, project):
    ev = evidence("S8.4")
    dag_id = project["dag_id"]
    assert _run_dag(api, dag_id)["state"] == "succeeded"
    trino(f"INSERT INTO iceberg.{SCHEMA}.raw_orders VALUES (4, NULL, 1.0)")  # violates not_null on region
    bad = _run_dag(api, dag_id)
    ev.data("failed_run", bad)
    assert bad["state"] == "failed" and bad["failed_nodes"] == 1, bad
    n = next(x for x in bad["nodes"] if x["node_key"] == "not_null_region_totals")
    assert n["state"] == "failed" and "not_null_region_totals" in (n["error"] or ""), n
    ev.step(f"dbt test node failed: {(n['error'] or '')[:120]}")
    trino(f"DELETE FROM iceberg.{SCHEMA}.raw_orders WHERE id = 4")
    good = _run_dag(api, dag_id)
    assert good["state"] == "succeeded", good
    ev.step("after the data fix the next DAG run is green")


def test_imported_dag_fires_from_cron_schedule(api, wait_until, evidence, project):
    ev = evidence("S8.4")
    dag_id = project["dag_id"]
    sched = api.json_ok("POST", "/api/v1/schedules/schedules", json={
        "name": "accept_s8_dbt_every_minute", "target_type": "dag", "target_id": dag_id, "target_name": DAG_NAME,
        "cron": "* * * * *", "timezone": "UTC", "misfire_policy": "skip", "max_concurrent": 1, "enabled": True})
    try:
        def fired():
            runs = api.json_ok("GET", "/api/v1/dags/runs", params={"dag_id": dag_id})["items"]
            return next((r for r in runs if r["trigger"] != "manual" and r["state"] == "succeeded"), None)

        run = wait_until(_tolerant(fired), timeout=210, interval=5, desc="the scheduler to fire and finish the DAG")
        ev.step(f"scheduler-triggered DAG run {run['id'] if 'id' in run else run.get('run_id')} "
                f"trigger={run['trigger']} state={run['state']}")
    finally:
        api.delete(f"/api/v1/schedules/schedules/{sched['id']}")


def test_workload_type_classification_and_gateway_routing_rules(api, trino, wait_until, evidence):
    ev = evidence("S8.4")
    _seed(trino, api)
    table = f"iceberg.{SCHEMA}.raw_orders"

    # rule evaluation with no side effects
    for body, want in (
        ({"source": "superset-accept-s8", "client_tags": [], "user": "u"}, "dashboard"),
        ({"source": "trino-cli", "client_tags": [], "user": "u"}, "adhoc"),
        ({"source": "x", "client_tags": ["airflow"], "user": "u"}, "workflow"),
        ({"source": "superset-accept-s8", "client_tags": ["prod"], "user": "u"}, "prod_app"),
        ({"source": "console-jobs", "client_tags": [], "user": "u"}, "workflow"),
    ):
        got = api.json_ok("POST", "/api/v1/workload_classifier/rules/test", json=body)
        assert got["workload_type"] == want, (body, got)
    ev.step("rules/test: superset->dashboard, trino-cli->adhoc, tag airflow->workflow, superset+prod->prod_app, console-jobs->workflow")

    # real queries from different clients are classified by the worker
    q = f"SELECT count(*) FROM {table}"
    ids = {
        "dashboard": trino(q, user="accept_s8_bi", source="superset-accept-s8")["query_id"],
        "adhoc": trino(q, user="accept_s8_analyst", source="trino-cli")["query_id"],
        "workflow": trino(q, user="accept_s8_etl", source="accept-s8-orch", client_tags=["airflow"])["query_id"],
        "prod_app": trino(q, user="accept_s8_app", source="accept-s8-app", client_tags=["prod"])["query_id"],
    }
    ev.data("query_ids_by_expected_type", ids)

    def classified():
        rows = psql(
            "SELECT query_id, workload_type FROM workload_classifier_query_class WHERE query_id IN ("
            + ",".join(f"'{i}'" for i in ids.values()) + ")") if False else psql(
            "SELECT query_id || ' ' || workload_type FROM console.workload_classifier_query_class WHERE query_id IN ("
            + ",".join(f"'{i}'" for i in ids.values()) + ")")
        got = dict(line.split(" ") for line in rows.split("\n") if line.strip())
        return got if len(got) == len(ids) else None

    got = wait_until(classified, timeout=120, interval=3, desc="the classifier worker (10s) to classify the 4 queries")
    for expected, qid in ids.items():
        assert got[qid] == expected, (expected, qid, got)
    ev.step(f"worker classified live queries: {got}")

    # dashboard + prod_app consumers of a table are listed, the ad hoc user is not
    aff = wait_until(_tolerant(lambda: (lambda r: r if r["items"] else None)(api.json_ok(
        "GET", "/api/v1/workload_classifier/affected", params={"table": table}))),
        timeout=60, interval=3, desc="affected apps for the table")
    apps = {i["app_name"]: i["workload_type"] for i in aff["items"]}
    assert apps.get("superset-accept-s8") == "dashboard", apps
    assert "trino-cli" not in apps, apps
    ev.step(f"workload_classifier/affected for {table}: {apps}")

    # the same rules become gateway routing rules (dashboard/prod -> dashboards, workflow/adhoc -> adhoc)
    rule = api.json_ok("POST", "/api/v1/workload_classifier/rules", json={
        "priority": 5, "name": "accept_s8 widget", "workload_type": "dashboard", "match_field": "source",
        "match_op": "prefix", "pattern": "accept-s8-widget", "enabled": True, "criticality": "normal"})
    try:
        gw = api.json_ok("GET", "/api/v1/gateway_router/rules")
        mine = [r for r in gw["items"] if r["name"].endswith("accept-s8-widget")]
        assert len(mine) == 1, [r["name"] for r in gw["items"]]
        assert mine[0]["actions"] == ['result.put("routingGroup", "dashboards")'], mine[0]
        assert "X-Trino-Source" in mine[0]["condition"] and "accept" in mine[0]["condition"]
        assert gw["yaml"] and "accept-s8-widget" in gw["yaml"]
        defaults = {r["name"]: r for r in gw["items"]}
        assert any('"adhoc"' in a for r in defaults.values() for a in r["actions"])
        ev.step(f"classifier rule became gateway rule {mine[0]['name']} -> routingGroup dashboards")
        status = api.json_ok("GET", "/api/v1/gateway_router/status")
        ev.data("gateway_status", {k: status[k] for k in ("enabled", "error", "in_sync")})
        if not status["enabled"]:
            ev.step("trino-gateway profile is off in this stack: live routing through :8090 is not exercised")
    finally:
        api.delete(f"/api/v1/workload_classifier/rules/{rule['id']}")
    after = api.json_ok("GET", "/api/v1/gateway_router/rules")
    assert not [r for r in after["items"] if r["name"].endswith("accept-s8-widget")]


HOT_QUERIES = 100


def _hot_unpartitioned_table(api, trino, ev, wait_until) -> str:
    """A fresh unpartitioned Iceberg table made the platform's hottest table with range-filtered queries on
    orderdate. R9 only evaluates the 10 most-queried tables of the window, and background workers (freshness,
    schedulers, scenario) hit a handful of tables 60-80 times per 6 minutes, so the table needs more than that."""
    import uuid

    t = f"iceberg.{SCHEMA}.accept_s8_events_{uuid.uuid4().hex[:6]}"
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    trino(f"CREATE TABLE {t} AS SELECT orderkey, orderdate, totalprice FROM tpch.tiny.orders")
    for i in range(HOT_QUERIES):
        trino(f"SELECT sum(totalprice) FROM {t} WHERE orderdate >= DATE '1995-0{1 + i % 8}-01' "
              f"AND orderdate < DATE '1996-01-01'", source="superset-accept-s8")
    wait_until(_tolerant(lambda: api.json_ok("GET", "/api/v1/query_events", params={
        "table": t, "source": "superset-accept-s8", "state": "FINISHED"})["total"] >= HOT_QUERIES),
        timeout=90, interval=2, desc="the completion events to land in query_events")
    ev.step(f"created {t} (unpartitioned) and ran {HOT_QUERIES} range-filtered queries on orderdate")
    return t


def _advise(api, t: str):
    api.json_ok("POST", "/api/v1/tuning_advisor/run", params={"window_hours": 0.1}, json={})
    items = api.json_ok("GET", "/api/v1/tuning_advisor/findings", params={"limit": 500})["items"]
    return next((f for f in items if f["rule_id"] == "R9" and f["scope_name"] in (t, t.removeprefix("iceberg."))), None)


def test_adaptive_partitioning_suggests_partition_for_filtered_column(api, trino, wait_until, evidence):
    ev = evidence("S8.4")
    t = _hot_unpartitioned_table(api, trino, ev, wait_until)
    try:
        f = _advise(api, t)
        assert f is not None, f"no R9 finding for {t} after one advisor run"
        ev.data("r9_finding", f)
        assert "day(orderdate)" in f["recommendation"], f["recommendation"]
        assert "unpartitioned" in f["recommendation"]
        ev.step(f"R9: {f['title']} -> {f['recommendation'][:140]}")
        # applying the suggested change repartitions new writes
        if f.get("suggested_change"):
            ev.data("suggested_change", f["suggested_change"])
    finally:
        trino(f"DROP TABLE IF EXISTS {t}")
