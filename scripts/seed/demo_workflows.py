#!/usr/bin/env python3
"""Idempotent demo workflow seeder (jobs, DAG, managed MVs, schedule, first runs).

Creates everything over the control-plane HTTP API (X-Starkey-User: admin), matched by name.
Existing objects are left alone, and first runs / first MV refreshes are only triggered when the
object has never run, so a second invocation makes no changes.

Usage:
    python scripts/seed/demo_workflows.py [--api http://localhost:8700] [--timeout 180]

Exit status is 1 when a request failed or a run did not reach its expected state.
"""

from __future__ import annotations

import argparse
import sys
import time
from typing import Any

from demo_config import (  # reuse the urllib client (script dir is on sys.path)
    Api,
    ApiError,
)

SCHEMA = "demo_wf"
CAT = "iceberg"
DAG_NAME = "demo_wf_daily_pipeline"
BROKEN = "demo_wf_broken_feed"
TERMINAL = {"succeeded", "failed", "cancelled"}


def _sql(*stmts: str) -> list[dict[str, str]]:
    return [{"kind": "sql", "sql": s} for s in stmts]


T = f"{CAT}.{SCHEMA}"
JOBS: list[dict[str, Any]] = [
    {
        "name": "demo_wf_ingest_orders",
        "team": "data-eng",
        "description": "Stage cleaned orders into the demo_wf schema.",
        "statements": _sql(
            f"CREATE SCHEMA IF NOT EXISTS {T}",
            f"CREATE OR REPLACE TABLE {T}.orders_clean AS "
            "SELECT order_key, customer_key, order_status, order_priority, total_price, order_date "
            f"FROM {CAT}.stg.stg_orders WHERE total_price > 0",
        ),
    },
    {
        "name": "demo_wf_customer_segments",
        "team": "analytics",
        "description": "Customers and balances per market segment and region.",
        "statements": _sql(
            f"CREATE OR REPLACE TABLE {T}.customer_segments AS "
            "SELECT region_name, market_segment, count(*) AS customers, "
            "round(sum(account_balance), 2) AS total_balance "
            f"FROM {CAT}.stg.stg_customers GROUP BY 1, 2",
        ),
    },
    {
        "name": "demo_wf_monthly_revenue",
        "team": "finance",
        "description": "Monthly revenue and order counts from the cleaned orders.",
        "statements": _sql(
            f"CREATE OR REPLACE TABLE {T}.monthly_revenue AS "
            "SELECT date_trunc('month', order_date) AS month, count(*) AS orders, "
            f"round(sum(total_price), 2) AS revenue FROM {T}.orders_clean GROUP BY 1",
        ),
    },
    {
        "name": "demo_wf_customer_value",
        "team": "marketing",
        "description": "Order value per customer joined with segment attributes.",
        "statements": _sql(
            f"CREATE OR REPLACE TABLE {T}.customer_value AS "
            "SELECT c.customer_key, c.market_segment, c.region_name, count(o.order_key) AS orders, "
            f"round(sum(o.total_price), 2) AS lifetime_value FROM {CAT}.stg.stg_customers c "
            f"JOIN {T}.orders_clean o ON o.customer_key = c.customer_key GROUP BY 1, 2, 3",
        ),
    },
    {
        "name": BROKEN,
        "team": "data-eng",
        "description": "Deliberately failing job (selects a missing column) to populate failure views.",
        "retries": 0,
        "statements": _sql(
            f"CREATE OR REPLACE TABLE {T}.broken_feed AS "
            f"SELECT order_key, nonexistent_column FROM {CAT}.stg.stg_orders"
        ),
    },
]

DAG_NODES = [
    ("ingest", "demo_wf_ingest_orders"),
    ("segments", "demo_wf_customer_segments"),
    ("revenue", "demo_wf_monthly_revenue"),
    ("value", "demo_wf_customer_value"),
]
DAG_EDGES = [("ingest", "revenue"), ("ingest", "value"), ("segments", "value")]

MVS: list[dict[str, Any]] = [
    {
        "name": "demo_wf_mv_revenue_by_month",
        "team": "finance",
        "description": "Monthly revenue rolled up from the daily revenue mart.",
        "definition_sql": "SELECT date_trunc('month', order_date) AS month, sum(order_count) AS orders, "
        f"round(sum(revenue), 2) AS revenue FROM {CAT}.marts.mart_daily_revenue GROUP BY 1",
    },
    {
        "name": "demo_wf_mv_top_customers",
        "team": "analytics",
        "description": "Top 100 customers by lifetime value from the customer LTV mart.",
        "definition_sql": "SELECT customer_key, customer_name, nation_name, region_name, lifetime_value "
        f"FROM {CAT}.marts.mart_customer_ltv ORDER BY lifetime_value DESC LIMIT 100",
    },
]


def items(res: Any) -> list[dict[str, Any]]:
    return list(res.get("items", []) if isinstance(res, dict) else res or [])


def wait(fetch: Any, label: str, timeout: float) -> str:
    end = time.monotonic() + timeout
    state = "?"
    while time.monotonic() < end:
        state = fetch().get("state", "?")
        if state in TERMINAL:
            break
        time.sleep(3)
    print(f"  {label}: {state}")
    return state


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--api", default="http://localhost:8700")
    ap.add_argument("--timeout", type=float, default=180.0)
    args = ap.parse_args()
    api = Api(args.api, "admin")
    changes = 0
    bad = 0

    # write grants: workflow_rbac rejects jobs writing into schemas their team has no grant on
    granted = {
        (g["team"], g["catalog"], g["schema_name"])
        for g in items(api.get("/api/v1/workflow_rbac/grants"))
    }
    for team in sorted({j["team"] for j in JOBS}):
        if (team, CAT, SCHEMA) not in granted:
            api.call(
                "POST",
                "/api/v1/workflow_rbac/grants",
                {
                    "team": team,
                    "catalog": CAT,
                    "schema_name": SCHEMA,
                    "allow_write": True,
                },
            )
            print(f"  grant {team} write on {CAT}.{SCHEMA}")
            changes += 1

    # jobs
    jobs = {j["name"]: j for j in items(api.get("/api/v1/jobs/jobs?limit=1000"))}
    for spec in JOBS:
        if spec["name"] in jobs:
            continue
        body = {
            "owner": "admin",
            "catalog": CAT,
            "retries": 1,
            "retry_backoff_s": 5,
            **spec,
        }
        jobs[spec["name"]] = api.call("POST", "/api/v1/jobs/jobs", body)
        print(f"  create job {spec['name']}")
        changes += 1
    ids = {n: j["id"] for n, j in jobs.items()}

    # DAG
    dags = {d["name"]: d for d in items(api.get("/api/v1/dags/dags"))}
    dag = dags.get(DAG_NAME)
    if dag is None:
        body = {
            "name": DAG_NAME,
            "team": "data-eng",
            "owner": "admin",
            "description": "Daily demo pipeline: stage orders, build revenue and customer-value tables.",
            "max_parallel": 2,
            "nodes": [{"key": k, "job_id": ids[j]} for k, j in DAG_NODES],
            "edges": [{"from": a, "to": b} for a, b in DAG_EDGES],
        }
        dag = api.call("POST", "/api/v1/dags/dags", body)
        print(f"  create dag {DAG_NAME}")
        changes += 1
    dag_id = dag["id"] if isinstance(dag, dict) and "id" in dag else dag

    # schedule
    sched_name = f"{DAG_NAME}_daily"
    if sched_name not in {
        s["name"] for s in items(api.get("/api/v1/schedules/schedules"))
    }:
        api.call(
            "POST",
            "/api/v1/schedules/schedules",
            {
                "name": sched_name,
                "target_type": "dag",
                "target_id": str(dag_id),
                "target_name": DAG_NAME,
                "cron": "0 6 * * *",
                "timezone": "UTC",
            },
        )
        print(f"  create schedule {sched_name} (0 6 * * * UTC)")
        changes += 1

    # first runs (only when never run)
    if not items(api.get(f"/api/v1/dags/runs?dag_id={dag_id}")):
        run = api.call("POST", f"/api/v1/dags/dags/{dag_id}/run", {})
        rid = run.get("run_id") or run.get("id")
        print(f"  trigger dag run {rid}")
        changes += 1
        if (
            wait(
                lambda: api.get(f"/api/v1/dags/runs/{rid}"),
                f"dag run {rid}",
                args.timeout,
            )
            != "succeeded"
        ):
            bad += 1
    bid = ids[BROKEN]
    if not items(api.get(f"/api/v1/jobs/runs?job_id={bid}")):
        run = api.call("POST", f"/api/v1/jobs/jobs/{bid}/run", {})
        rid = run.get("run_id") or run.get("id")
        print(f"  trigger broken job run {rid}")
        changes += 1
        if (
            wait(
                lambda: api.get(f"/api/v1/jobs/runs/{rid}"),
                f"broken job run {rid}",
                args.timeout,
            )
            != "failed"
        ):
            bad += 1

    # managed MVs (after the pipeline so the demo_wf schema exists)
    existing = {m["name"]: m for m in items(api.get("/api/v1/managed_mv/mvs"))}
    for spec in MVS:
        mv = existing.get(spec["name"])
        if mv is None:
            mv = api.call(
                "POST",
                "/api/v1/managed_mv/mvs",
                {
                    "catalog": CAT,
                    "schema_name": SCHEMA,
                    "refresh_mode": "replace",
                    "owner": "admin",
                    **spec,
                },
            )
            print(f"  create managed mv {spec['name']}")
            changes += 1
        if not mv.get("live_version"):
            res = api.call(
                "POST",
                f"/api/v1/managed_mv/mvs/{mv['id']}/refresh?wait=true&timeout_s={int(args.timeout)}",
                {},
            )
            print(
                f"  refresh mv {spec['name']}: {res.get('state')} {res.get('error') or ''}"
            )
            changes += 1
            if res.get("state") != "succeeded":
                bad += 1

    print(
        f"demo_workflows: {changes} change(s)"
        + (f", {bad} problem(s)" if bad else ", no-op" if not changes else "")
    )
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ApiError as e:
        print(f"ERROR {e}", file=sys.stderr)
        sys.exit(1)
