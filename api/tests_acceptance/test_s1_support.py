"""Shared helpers for the section 1 acceptance tests (no tests here; imported by test_s1_*.py).

Everything the section 1 tests create is prefixed accept_s1_. `purge()` removes leftovers of a previous run
(schedules, triggers, groups, DAGs, MVs, jobs by name prefix) so every test starts from a clean slate and can
be re-run; objects stay in place after the test so they can be inspected in the UI.
"""

from __future__ import annotations

from typing import Any

SCHEMA = "accept_s1"
TERMINAL_JOB = ("succeeded", "failed", "cancelled")
TERMINAL_DAG = ("succeeded", "failed", "held", "cancelled")


def job_body(name: str, statements: list[str], *, retries: int = 0, team: str | None = None, **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": name, "retries": retries, "retry_backoff_s": 1, "timeout_s": 300,
        "catalog": "iceberg", "schema": SCHEMA, "labels": {"accept": "s1"},
        "statements": [{"kind": "sql", "sql": s} for s in statements], **kw,
    }
    if team:
        body["team"] = team
    return body


def items(res: Any) -> list[dict[str, Any]]:
    return res["items"] if isinstance(res, dict) else res


def purge(api: Any, prefix: str) -> None:
    """Delete schedules, triggers, groups, DAGs, MVs and jobs whose name starts with prefix (best effort)."""
    for s in items(api.json_ok("GET", "/api/v1/schedules/schedules")):
        if str(s.get("name") or "").__contains__(prefix) or str(s.get("target_name") or "").startswith(prefix):
            api.delete(f"/api/v1/schedules/schedules/{s['id']}")
    jobs = {j["id"]: j for j in items(api.json_ok("GET", "/api/v1/jobs/jobs")) if j["name"].__contains__(prefix)}
    dags = {d["id"]: d for d in items(api.json_ok("GET", "/api/v1/dags/dags")) if d["name"].__contains__(prefix)}
    for t in items(api.json_ok("GET", "/api/v1/event_triggers/triggers")):
        if t["target_id"] in jobs or t["target_id"] in dags or str(t.get("watch_fqn", "")).startswith(
                f"iceberg.{SCHEMA}.{prefix}"):
            api.delete(f"/api/v1/event_triggers/triggers/{t['id']}")
    for g in items(api.json_ok("GET", "/api/v1/mv_groups/groups")):
        if g["name"].__contains__(prefix):
            api.delete(f"/api/v1/mv_groups/groups/{g['id']}")
    for d in dags.values():
        api.delete(f"/api/v1/dags/dags/{d['id']}")
    for m in items(api.json_ok("GET", "/api/v1/managed_mv/mvs")):
        if m["schema_name"] == SCHEMA and m["name"].__contains__(prefix):
            api.delete(f"/api/v1/managed_mv/mvs/{m['id']}")
    for j in jobs.values():
        api.delete(f"/api/v1/jobs/jobs/{j['id']}")


def drop_tables(trino: Any, *names: str) -> None:
    for n in names:
        trino(f"DROP TABLE IF EXISTS iceberg.{SCHEMA}.{n}")


def wait_job_run(api: Any, wait_until: Any, run_id: str, timeout: float = 120) -> dict[str, Any]:
    return wait_until(
        lambda: (r := api.json_ok("GET", f"/api/v1/jobs/runs/{run_id}"))["state"] in TERMINAL_JOB and r,
        timeout=timeout, interval=1, desc=f"job run {run_id} to finish")


def wait_dag_run(api: Any, wait_until: Any, run_id: str, timeout: float = 180) -> dict[str, Any]:
    return wait_until(
        lambda: (r := api.json_ok("GET", f"/api/v1/dags/runs/{run_id}"))["state"] in TERMINAL_DAG and r,
        timeout=timeout, interval=2, desc=f"dag run {run_id} to finish")


def node_map(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {n["node_key"]: n for n in run["nodes"]}
