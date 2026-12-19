#!/usr/bin/env python3
"""Acme Retail daily revenue pipeline: an end-to-end Trino Console scenario.

One realistic use case that exercises most of docs/wishlist.md, driven only through the
Trino Console HTTP API (X-Console-User picks the acting user; 'admin' is the settings admin):

  * sources   iceberg.acme_src.{orders,lineitem,customer,supplier,part,nation,region}, copied
              from tpch.tiny by the job acme_src_bootstrap (dimensions) and reloaded daily by
              acme_land_facts (orders, lineitem). The break step renames a supplier column here
              without touching seed data.
  * staging   acme_stg_orders / acme_stg_lineitem SQL jobs (team data-eng) -> iceberg.acme.stg_*
  * MVs       managed MVs revenue_by_region, customer_ltv, supplier_scorecard, part_demand
              (data-eng, each reading different sources) and exec_kpi (finance) joining all four;
              each MV has its generated refresh job.
  * DAG       acme_daily_revenue: land -> staging -> 4 MVs -> exec_kpi (hold_until_fresh), scheduled
              daily 06:00 UTC; plus mv_group acme_exec_kpi (the documented coordinated-refresh view).
  * reliability  freshness SLAs (exec_kpi daily_by 06:00 UTC; supplier_scorecard max_age 10 min),
              quality checks on the staging tables (trigger_on_write + daily cron).
  * governance   contacts/tags on the acme schemas and tables, workflow_rbac grants, team notify
              channels (webhook-sink + Mailpit email) and routes so failures reach the owning team.
  * consumers    fiona.finance subscribes to exec_kpi (include_upstream); impact_analysis consumers
              'Exec Revenue Dashboard' and 'pricing-service' plus reads of exec_kpi as superset /
              prod-app-pricing so workload types and usage see them.

Subcommands (each prints JSON evidence):
  setup   create/update everything (idempotent; a second run changes nothing)
  run     trigger the DAG, wait until terminal, print node states
  break   rename iceberg.acme_src.supplier.acctbal -> account_balance, run the DAG, wait
  fix     rename it back, retry_failed on the failed/held DAG run (else a new run), wait
  status  JSON summary: last DAG run, MV states, incidents, SLA states, notifications, subscriptions

Usage:
    python scripts/scenario/acme_retail.py setup|run|break|fix|status [--api http://localhost:8700]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "seed"))

from demo_config import Api, ApiError  # noqa: E402  (shared urllib JSON client)

CAT = "iceberg"
SRC = "acme_src"
SCH = "acme"
DAG_NAME = "acme_daily_revenue"
GROUP_NAME = "acme_exec_kpi"
TERMINAL = {"succeeded", "failed", "held", "cancelled"}

ADMIN = "admin"
DE_ADMIN = "dan.pipe"  # data-eng team admin
DE = "eve.etl"  # data-eng editor: builds and runs the pipeline
FIN_ADMIN = "fin.fox"  # finance team admin
FIN = "gina.ledger"  # finance editor: owns exec_kpi
SUBSCRIBER = "fiona.finance"
DASH_USER, DASH_SOURCE = "exec.dash", "superset"
APP_USER, APP_SOURCE = "svc.pricing", "prod-app-pricing"

SINK = "http://webhook-sink:8099/hook"
SINK_HOST = "http://localhost:8099"
MAILPIT_HOST = "http://localhost:8025"

# The break renames this column; only supplier_scorecard reads it.
BREAK_TABLE = f"{CAT}.{SRC}.supplier"
BREAK_COL, BROKEN_COL = "acctbal", "account_balance"

SOURCES = ["orders", "lineitem", "customer", "supplier", "part", "nation", "region"]
DIMENSIONS = ["customer", "supplier", "part", "nation", "region"]
FACTS = ["orders", "lineitem"]


def fq(schema: str, name: str) -> str:
    return f"{CAT}.{schema}.{name}"


def _sql(*stmts: str) -> list[dict[str, str]]:
    return [{"kind": "sql", "sql": s} for s in stmts]


# ---------------------------------------------------------------- definitions
TEAMS = {
    "data-eng": {"cost_center": "CC-4004", "oncall": "dataeng-oncall@example.com"},
    "finance": {"cost_center": "CC-2002", "oncall": "finance-oncall@example.com"},
}
MEMBERS = [
    ("data-eng", DE_ADMIN, "admin"),
    ("data-eng", DE, "editor"),
    ("finance", FIN_ADMIN, "admin"),
    ("finance", FIN, "editor"),
    ("finance", SUBSCRIBER, "viewer"),
]
GRANTS = [("data-eng", CAT, SRC), ("data-eng", CAT, SCH), ("finance", CAT, SCH)]

JOBS: list[dict[str, Any]] = [
    {
        "name": "acme_src_bootstrap",
        "description": "Create the acme schemas and copy the tpch.tiny dimension tables into iceberg.acme_src "
                       "(CREATE IF NOT EXISTS: never resets a source the break step changed).",
        "statements": _sql(
            f"CREATE SCHEMA IF NOT EXISTS {CAT}.{SRC}",
            f"CREATE SCHEMA IF NOT EXISTS {CAT}.{SCH}",
            *[f"CREATE TABLE IF NOT EXISTS {fq(SRC, t)} AS SELECT * FROM tpch.tiny.{t}" for t in SOURCES],
        ),
    },
    {
        "name": "acme_land_facts",
        "description": "Daily landing of the order facts (orders, lineitem) into iceberg.acme_src.",
        "statements": _sql(*[
            s for t in FACTS
            for s in (f"DELETE FROM {fq(SRC, t)}", f"INSERT INTO {fq(SRC, t)} SELECT * FROM tpch.tiny.{t}")
        ]),
    },
    {
        "name": "acme_stg_orders",
        "description": "Staging: cleaned orders for the revenue marts.",
        "statements": _sql(
            f"CREATE OR REPLACE TABLE {fq(SCH, 'stg_orders')} AS "
            "SELECT orderkey, custkey, orderstatus, totalprice, orderdate, orderpriority "
            f"FROM {fq(SRC, 'orders')} WHERE totalprice > 0"
        ),
    },
    {
        "name": "acme_stg_lineitem",
        "description": "Staging: line items with net revenue for the supplier and part marts.",
        "statements": _sql(
            f"CREATE OR REPLACE TABLE {fq(SCH, 'stg_lineitem')} AS "
            "SELECT orderkey, partkey, suppkey, quantity, extendedprice, discount, "
            "extendedprice * (1 - discount) AS net_revenue, returnflag, shipdate "
            f"FROM {fq(SRC, 'lineitem')}"
        ),
    },
]
for _j in JOBS:
    _j.update(team="data-eng", owner=DE, catalog=CAT, schema_name=SCH, retries=1, retry_backoff_s=5, timeout_s=900)

MVS: list[dict[str, Any]] = [
    {
        "name": "revenue_by_region",
        "team": "data-eng", "owner": DE, "user": DE,
        "description": "Revenue, orders and customers per region (orders/customer/nation/region).",
        "definition_sql": (
            "SELECT r.name AS region, count(DISTINCT o.orderkey) AS orders, count(DISTINCT o.custkey) AS customers, "
            "sum(o.totalprice) AS revenue "
            f"FROM {fq(SCH, 'stg_orders')} o JOIN {fq(SRC, 'customer')} c ON o.custkey = c.custkey "
            f"JOIN {fq(SRC, 'nation')} n ON c.nationkey = n.nationkey "
            f"JOIN {fq(SRC, 'region')} r ON n.regionkey = r.regionkey GROUP BY r.name"
        ),
    },
    {
        "name": "customer_ltv",
        "team": "data-eng", "owner": DE, "user": DE,
        "description": "Customer lifetime value (orders/customer).",
        "definition_sql": (
            "SELECT c.custkey, c.name AS customer, c.mktsegment AS segment, count(*) AS orders, "
            "sum(o.totalprice) AS lifetime_value, max(o.orderdate) AS last_order_date "
            f"FROM {fq(SCH, 'stg_orders')} o JOIN {fq(SRC, 'customer')} c ON o.custkey = c.custkey "
            "GROUP BY c.custkey, c.name, c.mktsegment"
        ),
    },
    {
        "name": "supplier_scorecard",
        "team": "data-eng", "owner": DE, "user": DE,
        "description": "Supplier scorecard: volume, net revenue, returns, account balance (lineitem/supplier).",
        "definition_sql": (
            f"SELECT s.suppkey, s.name AS supplier, s.{BREAK_COL} AS account_balance, count(*) AS line_items, "
            "sum(l.net_revenue) AS net_revenue, avg(l.discount) AS avg_discount, "
            "avg(CASE WHEN l.returnflag = 'R' THEN 1.0 ELSE 0.0 END) AS return_rate "
            f"FROM {fq(SCH, 'stg_lineitem')} l JOIN {fq(SRC, 'supplier')} s ON l.suppkey = s.suppkey "
            f"GROUP BY s.suppkey, s.name, s.{BREAK_COL}"
        ),
    },
    {
        "name": "part_demand",
        "team": "data-eng", "owner": DE, "user": DE,
        "description": "Units and net revenue per part (lineitem/part).",
        "definition_sql": (
            "SELECT p.partkey, p.name AS part, p.brand, p.type AS part_type, sum(l.quantity) AS units, "
            "sum(l.net_revenue) AS net_revenue "
            f"FROM {fq(SCH, 'stg_lineitem')} l JOIN {fq(SRC, 'part')} p ON l.partkey = p.partkey "
            "GROUP BY p.partkey, p.name, p.brand, p.type"
        ),
    },
    {
        "name": "exec_kpi",
        "team": "finance", "owner": FIN, "user": FIN,
        "description": "Executive revenue KPIs; combines the four acme marts. Refreshes only after all four succeed.",
        "definition_sql": (
            f"WITH reg AS (SELECT sum(revenue) AS total_revenue, max_by(region, revenue) AS top_region "
            f"FROM {fq(SCH, 'revenue_by_region')}), "
            f"ltv AS (SELECT count(*) AS active_customers, avg(lifetime_value) AS avg_customer_ltv "
            f"FROM {fq(SCH, 'customer_ltv')}), "
            f"sup AS (SELECT count(*) AS active_suppliers, avg(return_rate) AS avg_supplier_return_rate "
            f"FROM {fq(SCH, 'supplier_scorecard')}), "
            f"prt AS (SELECT sum(units) AS units_sold, max_by(part, units) AS top_part "
            f"FROM {fq(SCH, 'part_demand')}) "
            "SELECT CAST(current_timestamp AS timestamp(6) with time zone) AS computed_at, "
            "reg.total_revenue, reg.top_region, ltv.active_customers, ltv.avg_customer_ltv, "
            "sup.active_suppliers, sup.avg_supplier_return_rate, prt.units_sold, prt.top_part "
            "FROM reg CROSS JOIN ltv CROSS JOIN sup CROSS JOIN prt"
        ),
    },
]
MV_NAMES = [m["name"] for m in MVS]
UPSTREAM_MVS = MV_NAMES[:4]
EXEC = fq(SCH, "exec_kpi")

CHANNELS = [
    {"name": "acme-data-eng-webhook", "team": "data-eng", "type": "webhook",
     "config": {"url": f"{SINK}/acme-data-eng"}},
    {"name": "acme-data-eng-email", "team": "data-eng", "type": "email",
     "config": {"recipients": ["data-eng-oncall@acme.example"]}},
    {"name": "acme-finance-webhook", "team": "finance", "type": "webhook",
     "config": {"url": f"{SINK}/acme-finance"}},
    {"name": "acme-finance-email", "team": "finance", "type": "email",
     "config": {"recipients": ["finance-oncall@acme.example"]}},
]
# Failures on any acme object go to the owning team (team comes from the object's contacts).
ROUTES = [
    {"priority": 40, "match": {"fqn_prefix": f"{CAT}.{SCH}"}, "target": "team", "throttle_minutes": 30},
    {"priority": 41, "match": {"fqn_prefix": f"{CAT}.{SRC}"}, "target": "team", "throttle_minutes": 30},
]

DE_CONTACT = {"owner": DE_ADMIN, "team": "data-eng", "oncall": DE, "support_channel": "acme-data-eng-webhook"}
FIN_CONTACT = {"owner": FIN_ADMIN, "team": "finance", "oncall": FIN, "support_channel": "acme-finance-webhook"}
CONTACTS: dict[str, dict[str, str]] = {
    f"{CAT}.{SRC}": DE_CONTACT,
    f"{CAT}.{SCH}": DE_CONTACT,
    fq(SCH, "stg_orders"): DE_CONTACT,
    fq(SCH, "stg_lineitem"): DE_CONTACT,
    **{fq(SCH, n): DE_CONTACT for n in UPSTREAM_MVS},
    EXEC: FIN_CONTACT,
}
TAGS: dict[str, dict[str, str]] = {
    f"{CAT}.{SCH}": {"domain": "retail", "description": "Acme Retail daily revenue marts"},
    f"{CAT}.{SRC}": {"domain": "retail", "tier": "bronze"},
    fq(SCH, "customer_ltv") + ".customer": {"sensitivity": "pii"},
    EXEC: {"tier": "gold", "sensitivity": "internal"},
}

CHECKS = [
    {"fqn": fq(SCH, "stg_orders"), "name": "acme stg_orders has rows", "kind": "row_count_min",
     "params": {"min": 1000}},
    {"fqn": fq(SCH, "stg_orders"), "name": "acme stg_orders custkey not null", "kind": "null_pct_max",
     "params": {"column": "custkey", "max_pct": 0}},
    {"fqn": fq(SCH, "stg_lineitem"), "name": "acme stg_lineitem has rows", "kind": "row_count_min",
     "params": {"min": 50000}},
    {"fqn": fq(SCH, "stg_lineitem"), "name": "acme stg_lineitem suppkey not null", "kind": "null_pct_max",
     "params": {"column": "suppkey", "max_pct": 0}},
]
CHECK_CRON = "30 6 * * *"  # 30 minutes after the DAG; trigger_on_write also runs them on every staging write

SLAS = [
    {"fqn": EXEC, "kind": "daily_by", "deadline_time": "06:00", "tz": "UTC", "grace_minutes": 0, "owner": FIN_ADMIN},
    # fqn is unique per SLA, so the short max-age SLA sits on the MV the break step fails.
    {"fqn": fq(SCH, "supplier_scorecard"), "kind": "max_age", "max_age_minutes": 10, "grace_minutes": 0,
     "tz": "UTC", "owner": DE_ADMIN},
]

CONSUMERS = [
    {"name": "Exec Revenue Dashboard", "kind": "dashboard", "match_source": "^superset$",
     "match_user": r"^exec\.dash$", "audience_scope": "org", "audience_size": 250, "owner": FIN_ADMIN,
     "url": "http://superset.acme.example/dashboard/exec-revenue"},
    {"name": "pricing-service", "kind": "app", "match_source": "^prod-app-pricing$",
     "match_user": r"^svc\.pricing$", "audience_scope": "external", "audience_size": 0, "owner": DE_ADMIN,
     "url": "http://pricing.acme.example"},
]
CLASSIFIER_RULE = {"priority": 35, "name": "acme prod apps (source prod-app-*)", "workload_type": "prod_app",
                   "match_field": "source", "match_op": "prefix", "pattern": "prod-app-", "enabled": True,
                   "criticality": "critical"}


# ---------------------------------------------------------------- client helpers
class Scenario:
    def __init__(self, base: str, timeout_s: float) -> None:
        self.base = base.rstrip("/")
        self.timeout_s = timeout_s
        self._apis: dict[str, Api] = {}
        self.log: list[dict[str, Any]] = []

    def api(self, user: str) -> Api:
        if user not in self._apis:
            self._apis[user] = Api(self.base, user)
        return self._apis[user]

    def get(self, path: str, user: str = ADMIN) -> Any:
        return self.api(user).call("GET", path)

    def try_get(self, path: str, user: str = ADMIN) -> Any:
        try:
            return self.get(path, user)
        except ApiError as e:
            if e.status == 404:
                return None
            raise

    def write(self, method: str, path: str, body: Any, user: str, what: str, verb: str) -> Any:
        res = self.api(user).call(method, path, body)
        self.log.append({"action": verb, "what": what, "as": user})
        return res

    def note(self, what: str, verb: str = "unchanged") -> None:
        self.log.append({"action": verb, "what": what})

    @staticmethod
    def items(res: Any) -> list[dict[str, Any]]:
        return list(res.get("items", []) if isinstance(res, dict) else res or [])

    # -------------------------------------------------- SQL through the control plane
    def sql(self, text: str, user: str = ADMIN, source: str = "console-ui", tags: list[str] | None = None,
            max_rows: int = 100) -> dict[str, Any]:
        res = self.api(user).call("POST", "/api/v1/query", {
            "sql": text, "source": source, "client_tags": tags, "max_rows": max_rows,
        })
        rows = list(res.get("rows") or [])
        cols = [c["name"] for c in res.get("columns") or []]
        while res.get("next_token") and not res.get("error"):
            res = self.api(user).call(
                "GET", f"/api/v1/query/{res['query_id']}/results?token={res['next_token']}&max_rows={max_rows}")
            rows += res.get("rows") or []
            cols = cols or [c["name"] for c in res.get("columns") or []]
        if res.get("error"):
            raise ApiError(400, f"{res['error'].get('error_name')}: {res['error'].get('message')}")
        return {"query_id": res.get("query_id"), "columns": cols, "rows": rows}

    def columns_of(self, fqn: str) -> list[str]:
        cat, sch, tbl = fqn.split(".")
        res = self.sql(
            f"SELECT column_name FROM {cat}.information_schema.columns "
            f"WHERE table_schema = '{sch}' AND table_name = '{tbl}' ORDER BY ordinal_position", source="console-ui")
        return [r[0] for r in res["rows"]]

    # -------------------------------------------------- waiting
    def wait_job_run(self, run_id: str) -> dict[str, Any]:
        end = time.monotonic() + self.timeout_s
        while True:
            r = self.get(f"/api/v1/jobs/runs/{run_id}")
            if r.get("state") in ("succeeded", "failed", "cancelled") or time.monotonic() > end:
                return r
            time.sleep(1.5)

    def wait_dag_run(self, run_id: str) -> dict[str, Any]:
        end = time.monotonic() + self.timeout_s
        while True:
            r = self.get(f"/api/v1/dags/runs/{run_id}")
            if r.get("state") in TERMINAL or time.monotonic() > end:
                return r
            time.sleep(2)


def _norm_statements(st: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(s.get("kind", "sql"), " ".join(str(s.get("sql") or s.get("action")).split())) for s in st or []]


# ---------------------------------------------------------------- setup steps
def setup_teams(s: Scenario) -> None:
    teams = {t["name"]: t for t in s.items(s.get("/api/v1/teams"))}
    for name, want in TEAMS.items():
        if name not in teams:
            s.write("POST", "/api/v1/teams", {"name": name, **want}, ADMIN, f"team {name}", "create")
        else:
            s.note(f"team {name}")
    members = {(m["team"], m["user_name"]): m["role"] for m in s.items(s.get("/api/v1/teams/members"))}
    for team, user, role in MEMBERS:
        if members.get((team, user)) != role:
            s.write("POST", "/api/v1/teams/members", {"team": team, "user_name": user, "role": role}, ADMIN,
                    f"member {user}@{team}={role}", "upsert")
        else:
            s.note(f"member {user}@{team}")


def setup_grants(s: Scenario) -> None:
    have = {(g["team"], g["catalog"], g["schema_name"]): g["allow_write"]
            for g in s.items(s.get("/api/v1/workflow_rbac/grants"))}
    for team, cat, sch in GRANTS:
        if have.get((team, cat, sch)) is True:
            s.note(f"grant {team} -> {cat}.{sch}")
            continue
        s.write("POST", "/api/v1/workflow_rbac/grants",
                {"team": team, "catalog": cat, "schema_name": sch, "allow_write": True}, ADMIN,
                f"grant {team} -> {cat}.{sch}", "upsert")


def upsert_job(s: Scenario, spec: dict[str, Any]) -> dict[str, Any]:
    cur = s.try_get(f"/api/v1/jobs/jobs/{spec['name']}")
    if cur is None:
        return s.write("POST", "/api/v1/jobs/jobs", spec, spec["owner"], f"job {spec['name']}", "create")
    drift = _norm_statements(cur.get("statements")) != _norm_statements(spec["statements"]) or any(
        cur.get(k) != spec[k] for k in ("team", "owner", "description", "retries", "retry_backoff_s", "timeout_s",
                                        "catalog", "schema_name"))
    if drift:
        return s.write("PUT", f"/api/v1/jobs/jobs/{cur['id']}", spec, spec["owner"], f"job {spec['name']}",
                       "update (new version)")
    s.note(f"job {spec['name']} v{cur.get('current_version')}")
    return cur


def run_job_and_wait(s: Scenario, job_id: str, user: str) -> dict[str, Any]:
    rid = s.api(user).call("POST", f"/api/v1/jobs/jobs/{job_id}/run", {})["run_id"]
    r = s.wait_job_run(rid)
    return {"run_id": rid, "state": r.get("state"), "error": r.get("error"),
            "statements": [{"idx": x.get("idx"), "state": x.get("state"), "query_id": x.get("trino_query_id")}
                           for x in r.get("statements") or []]}


def upsert_mv(s: Scenario, m: dict[str, Any]) -> dict[str, Any]:
    f = fq(SCH, m["name"])
    cur = s.try_get(f"/api/v1/managed_mv/mvs/{f}")
    body = {"catalog": CAT, "schema": SCH, "name": m["name"], "definition_sql": m["definition_sql"],
            "owner": m["owner"], "team": m["team"], "description": m["description"], "keep_versions": 2}
    if cur is None:
        return s.write("POST", "/api/v1/managed_mv/mvs", body, m["user"], f"managed MV {f}", "create")
    patch = {k: body[k] for k in ("definition_sql", "owner", "team", "description")
             if " ".join(str(cur.get(k)).split()) != " ".join(str(body[k]).split())}
    if patch:
        return s.write("PUT", f"/api/v1/managed_mv/mvs/{cur['id']}", patch, m["user"], f"managed MV {f}",
                       f"update {sorted(patch)}")
    s.note(f"managed MV {f} (live v{cur.get('live_version')})")
    return cur


def dag_spec(jobs: dict[str, str], mvs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    nodes = [
        {"key": "land_facts", "job_id": jobs["acme_land_facts"]},
        {"key": "stg_orders", "job_id": jobs["acme_stg_orders"]},
        {"key": "stg_lineitem", "job_id": jobs["acme_stg_lineitem"]},
        *[{"key": f"mv_{n}", "job_id": mvs[n]["job_id"]} for n in UPSTREAM_MVS],
        {"key": "mv_exec_kpi", "job_id": mvs["exec_kpi"]["job_id"], "hold_until_fresh": True},
    ]
    for n in nodes:
        n.setdefault("hold_until_fresh", False)
        n["trigger_rule"] = "all_success"
        n["job_version"] = None
    edges = [
        {"from": "land_facts", "to": "stg_orders"},
        {"from": "land_facts", "to": "stg_lineitem"},
        {"from": "stg_orders", "to": "mv_revenue_by_region"},
        {"from": "stg_orders", "to": "mv_customer_ltv"},
        {"from": "stg_lineitem", "to": "mv_supplier_scorecard"},
        {"from": "stg_lineitem", "to": "mv_part_demand"},
        *[{"from": f"mv_{n}", "to": "mv_exec_kpi"} for n in UPSTREAM_MVS],
    ]
    return {
        "name": DAG_NAME, "team": "data-eng", "owner": DE, "max_parallel": 4,
        "description": "Acme Retail daily revenue: land facts -> staging -> 4 marts -> exec_kpi (holds and "
                       "explains when any mart fails).",
        "nodes": nodes, "edges": edges,
    }


def _graph_key(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> tuple[Any, Any]:
    ns = sorted((n["key"], str(n.get("job_id")), bool(n.get("hold_until_fresh")), n.get("trigger_rule") or
                 "all_success", n.get("job_version")) for n in nodes)
    es = sorted((e["from"], e["to"]) for e in edges)
    return ns, es


def upsert_dag(s: Scenario, spec: dict[str, Any]) -> dict[str, Any]:
    cur = s.try_get(f"/api/v1/dags/dags/{DAG_NAME}")
    if cur is None:
        return s.write("POST", "/api/v1/dags/dags", spec, DE, f"DAG {DAG_NAME}", "create")
    drift = _graph_key(cur["nodes"], cur["edges"]) != _graph_key(spec["nodes"], spec["edges"]) or any(
        cur.get(k) != spec[k] for k in ("team", "description", "max_parallel"))
    if drift:
        return s.write("PUT", f"/api/v1/dags/dags/{cur['id']}", spec, DE, f"DAG {DAG_NAME}", "update (new version)")
    s.note(f"DAG {DAG_NAME} v{cur.get('current_version')}")
    return cur


def upsert_group(s: Scenario) -> dict[str, Any]:
    want = {"name": GROUP_NAME, "target_mv": EXEC, "hold_until_fresh": True, "team": "finance",
            "description": "Coordinated refresh of exec_kpi: the four acme marts first, exec_kpi holds if any fails."}
    cur = next((g for g in s.items(s.get("/api/v1/mv_groups/groups")) if g["name"] == GROUP_NAME), None)
    if cur is None:
        return s.write("POST", "/api/v1/mv_groups/groups", want, FIN, f"mv_group {GROUP_NAME}", "create")
    s.note(f"mv_group {GROUP_NAME} (dag {cur.get('dag_id')})")
    return cur


def upsert_schedule(s: Scenario, dag_id: str) -> dict[str, Any]:
    want = {"name": f"{DAG_NAME} daily 06:00 UTC", "target_type": "dag", "target_id": dag_id,
            "target_name": DAG_NAME, "cron": "0 6 * * *", "timezone": "UTC", "misfire_policy": "skip",
            "max_concurrent": 1, "failure_limit": 5, "enabled": True}
    cur = s.items(s.get(f"/api/v1/schedules/schedules?target_type=dag&target_id={dag_id}"))
    if not cur:
        return s.write("POST", "/api/v1/schedules/schedules", want, DE, f"schedule {want['name']}", "create")
    c = cur[0]
    patch = {k: v for k, v in want.items() if k in ("name", "cron", "timezone", "misfire_policy", "enabled")
             and c.get(k) != v}
    if patch:
        return s.write("PATCH", f"/api/v1/schedules/schedules/{c['id']}", patch, ADMIN, f"schedule {want['name']}",
                       f"update {sorted(patch)}")
    s.note(f"schedule {c['name']} next {c.get('next_run_at')}")
    return c


def setup_slas(s: Scenario) -> list[dict[str, Any]]:
    have = {x["fqn"]: x for x in s.items(s.get("/api/v1/freshness_sla/slas"))}
    out = []
    for want in SLAS:
        cur = have.get(want["fqn"])
        if cur is None:
            out.append(s.write("POST", "/api/v1/freshness_sla/slas", want, ADMIN, f"SLA {want['kind']} {want['fqn']}",
                               "create"))
            continue

        def same(k: str, v: Any, cur: dict[str, Any] = cur) -> bool:
            c = cur.get(k)
            if k == "deadline_time" and isinstance(c, str):
                c = c[:5]
            return c == v

        patch = {k: v for k, v in want.items() if k != "fqn" and not same(k, v)}
        if patch:
            out.append(s.write("PUT", f"/api/v1/freshness_sla/slas/{cur['id']}", patch, ADMIN,
                               f"SLA {want['fqn']}", f"update {sorted(patch)}"))
        else:
            s.note(f"SLA {want['kind']} {want['fqn']}")
            out.append(cur)
    return out


def setup_checks(s: Scenario) -> None:
    for c in CHECKS:
        want = {**c, "trigger_on_write": True, "severity": "warning", "owner": DE, "enabled": True}
        cur = next((x for x in s.items(s.get(f"/api/v1/quality_checks/checks?fqn={c['fqn']}"))
                    if x["name"] == c["name"]), None)
        if cur is None:
            s.write("POST", "/api/v1/quality_checks/checks", {**want, "cron": CHECK_CRON, "timezone": "UTC"}, DE,
                    f"check {c['name']}", "create")
            continue
        cur = s.get(f"/api/v1/quality_checks/checks/{cur['id']}")  # the list omits the schedule
        drift = any(cur.get(k) != v for k, v in want.items()) or cur.get("cron") != CHECK_CRON
        if drift:
            s.write("PUT", f"/api/v1/quality_checks/checks/{cur['id']}",
                    {**want, "cron": CHECK_CRON, "timezone": "UTC"}, DE, f"check {c['name']}", "update")
        else:
            s.note(f"check {c['name']}")


def setup_channels_routes(s: Scenario) -> None:
    have = {c["name"]: c for c in s.items(s.get("/api/v1/notify/channels"))}
    for ch in CHANNELS:
        cur = have.get(ch["name"])
        if cur is None:
            s.write("POST", "/api/v1/notify/channels", {**ch, "enabled": True}, ADMIN, f"channel {ch['name']}",
                    "create")
        elif cur.get("team") != ch["team"] or cur.get("type") != ch["type"] or not cur.get("enabled") or (
                ch["type"] == "email" and cur.get("config") != ch["config"]):
            s.write("PUT", f"/api/v1/notify/channels/{cur['id']}", {**ch, "enabled": True}, ADMIN,
                    f"channel {ch['name']}", "update")
        else:
            s.note(f"channel {ch['name']}")
    routes = s.items(s.get("/api/v1/notify/routes"))
    for r in ROUTES:
        cur = next((x for x in routes if x.get("match") == r["match"] and x["target"] == r["target"]), None)
        if cur is None:
            s.write("POST", "/api/v1/notify/routes", {**r, "enabled": True}, ADMIN,
                    f"route {r['match']} -> {r['target']}", "create")
        elif cur["priority"] != r["priority"] or not cur["enabled"]:
            s.write("PUT", f"/api/v1/notify/routes/{cur['id']}", {"priority": r["priority"], "enabled": True}, ADMIN,
                    f"route {r['match']}", "update")
        else:
            s.note(f"route {r['match']} -> {r['target']} (#{cur['id']})")


def setup_governance(s: Scenario) -> None:
    for f, want in CONTACTS.items():
        cur = s.get(f"/api/v1/gov_tags/objects/{f}/contacts") or {}
        if any(cur.get(k) != v for k, v in want.items()):
            user = FIN_ADMIN if want["team"] == "finance" else DE_ADMIN
            s.write("PUT", f"/api/v1/gov_tags/objects/{f}/contacts", want, user, f"contacts {f}", "set")
        else:
            s.note(f"contacts {f}")
    for f, tags in TAGS.items():
        cur = {t["key"]: t["value"] for t in s.items(s.get(f"/api/v1/gov_tags/objects/{f}/tags"))}
        diff = {k: v for k, v in tags.items() if cur.get(k) != v}
        if diff:
            s.write("PUT", f"/api/v1/gov_tags/objects/{f}/tags", {"tags": diff}, DE_ADMIN, f"tags {f} {diff}", "set")
        else:
            s.note(f"tags {f}")


def setup_subscription(s: Scenario) -> None:
    mine = s.items(s.get("/api/v1/subscriptions/mine", SUBSCRIBER))
    cur = next((x for x in mine if x["subject_fqn"] == EXEC and x["subscriber"] == SUBSCRIBER), None)
    if cur and cur.get("include_upstream") and not cur.get("kinds"):
        s.note(f"subscription {SUBSCRIBER} -> {EXEC} (#{cur['id']})")
        return
    s.write("POST", "/api/v1/subscriptions/subs",
            {"subject_fqn": EXEC, "include_upstream": True, "kinds": [], "min_severity": "info"}, SUBSCRIBER,
            f"subscription {SUBSCRIBER} -> {EXEC}", "upsert")


def setup_consumers(s: Scenario) -> None:
    have = {c["name"]: c for c in s.items(s.get("/api/v1/impact_analysis/consumers"))}
    for c in CONSUMERS:
        cur = have.get(c["name"])
        if cur is None:
            s.write("POST", "/api/v1/impact_analysis/consumers", c, ADMIN, f"consumer {c['name']}", "create")
        elif any(cur.get(k) != v for k, v in c.items()):
            s.write("PUT", f"/api/v1/impact_analysis/consumers/{cur['id']}", c, ADMIN, f"consumer {c['name']}",
                    "update")
        else:
            s.note(f"consumer {c['name']}")
    rules = s.items(s.get("/api/v1/workload_classifier/rules"))
    cur = next((r for r in rules if r["name"] == CLASSIFIER_RULE["name"]), None)
    if cur is None:
        s.write("POST", "/api/v1/workload_classifier/rules", CLASSIFIER_RULE, ADMIN,
                f"classifier rule {CLASSIFIER_RULE['name']}", "create")
    else:
        s.note(f"classifier rule {CLASSIFIER_RULE['name']}")


def setup_trigger(s: Scenario, dag_id: str) -> None:
    """Late-arriving source data re-runs the DAG. Created disabled so it never fires behind the scenario."""
    f = fq(SRC, "orders")
    cur = s.items(s.get(f"/api/v1/event_triggers/triggers?target_type=dag&target_id={dag_id}"))
    if any(t["watch_fqn"] == f for t in cur):
        s.note(f"event trigger {f} -> dag (disabled)")
        return
    s.write("POST", "/api/v1/event_triggers/triggers",
            {"target_type": "dag", "target_id": dag_id, "watch_fqn": f, "debounce_s": 300, "enabled": False}, DE,
            f"event trigger {f} -> {DAG_NAME} (disabled)", "create")


def consumer_reads(s: Scenario) -> list[dict[str, Any]]:
    """Reads of exec_kpi as the exec dashboard (superset) and the pricing app, so usage/workload see them."""
    out = []
    reads = [
        (DASH_USER, DASH_SOURCE, ["dashboard:exec-revenue"],
         f"SELECT top_region, total_revenue, active_customers FROM {EXEC}"),
        (DASH_USER, DASH_SOURCE, ["dashboard:exec-revenue"], f"SELECT * FROM {EXEC}"),
        (APP_USER, APP_SOURCE, ["app:pricing"], f"SELECT avg_customer_ltv, units_sold, top_part FROM {EXEC}"),
        (APP_USER, APP_SOURCE, ["app:pricing"], f"SELECT avg_supplier_return_rate FROM {EXEC}"),
    ]
    for user, source, tags, q in reads:
        try:
            r = s.sql(q, user=user, source=source, tags=tags)
            out.append({"user": user, "source": source, "query_id": r["query_id"], "rows": len(r["rows"])})
        except ApiError as e:
            out.append({"user": user, "source": source, "error": str(e)})
    return out


def cmd_setup(s: Scenario) -> dict[str, Any]:
    setup_teams(s)
    setup_grants(s)
    jobs = {j["name"]: upsert_job(s, j) for j in JOBS}
    job_ids = {n: str(j["id"]) for n, j in jobs.items()}
    # sources must exist before the MVs are defined (managed_mv derives depends_on from them)
    boot = run_job_and_wait(s, job_ids["acme_src_bootstrap"], DE)
    mvs = {m["name"]: upsert_mv(s, m) for m in MVS}
    dag = upsert_dag(s, dag_spec(job_ids, mvs))
    group = upsert_group(s)
    sched = upsert_schedule(s, str(dag["id"]))
    slas = setup_slas(s)
    setup_checks(s)
    setup_channels_routes(s)
    setup_governance(s)
    setup_subscription(s)
    setup_consumers(s)
    setup_trigger(s, str(dag["id"]))
    changes = [x for x in s.log if x["action"] != "unchanged"]
    return {
        "step": "setup",
        "changes": len(changes),
        "actions": s.log,
        "bootstrap_run": boot,
        "jobs": job_ids,
        "mvs": {n: {"id": m["id"], "fqn": fq(SCH, n), "job_id": m.get("job_id"), "team": m.get("team"),
                    "depends_on": m.get("depends_on")} for n, m in mvs.items()},
        "dag": {"id": str(dag["id"]), "name": DAG_NAME, "version": dag.get("current_version")},
        "mv_group": {"id": group.get("id"), "name": GROUP_NAME, "dag_id": group.get("dag_id")},
        "schedule": {"id": str(sched.get("id")), "cron": sched.get("cron"), "timezone": sched.get("timezone"),
                     "next_run_at": sched.get("next_run_at")},
        "slas": [{"id": x.get("id"), "fqn": x.get("fqn"), "kind": x.get("kind")} for x in slas],
    }


# ---------------------------------------------------------------- run / break / fix
def _dag_id(s: Scenario) -> str:
    d = s.try_get(f"/api/v1/dags/dags/{DAG_NAME}")
    if d is None:
        raise SystemExit(f"DAG {DAG_NAME} not found; run `setup` first")
    return str(d["id"])


def summarize_run(run: dict[str, Any]) -> dict[str, Any]:
    return {
        "run_id": str(run.get("run_id") or run.get("id")),
        "state": run.get("state"),
        "trigger": run.get("trigger"),
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
        "duration_s": run.get("duration_s"),
        "nodes": {n["node_key"]: {k: v for k, v in {
            "state": n.get("state"), "job_run_id": str(n["job_run_id"]) if n.get("job_run_id") else None,
            "hold_reason": n.get("hold_reason"), "error": (n.get("error") or None) and str(n["error"])[:400],
        }.items() if v is not None} for n in run.get("nodes") or []},
    }


def trigger_and_wait(s: Scenario) -> dict[str, Any]:
    did = _dag_id(s)
    rid = s.api(DE).call("POST", f"/api/v1/dags/dags/{did}/run", {})["run_id"]
    return summarize_run(s.wait_dag_run(rid))


def cmd_run(s: Scenario) -> dict[str, Any]:
    res = {"step": "run", "dag_run": trigger_and_wait(s)}
    if res["dag_run"]["state"] == "succeeded":
        res["consumer_reads"] = consumer_reads(s)
        res["exec_kpi"] = s.sql(f"SELECT * FROM {EXEC}", user=FIN)
    return res


def cmd_break(s: Scenario) -> dict[str, Any]:
    cols = s.columns_of(BREAK_TABLE)
    if BREAK_COL in cols:
        q = s.sql(f"ALTER TABLE {BREAK_TABLE} RENAME COLUMN {BREAK_COL} TO {BROKEN_COL}", user=DE_ADMIN)
        alter = {"sql": f"ALTER TABLE {BREAK_TABLE} RENAME COLUMN {BREAK_COL} TO {BROKEN_COL}",
                 "query_id": q["query_id"]}
    else:
        alter = {"skipped": f"{BREAK_TABLE} already has {BROKEN_COL}"}
    run = trigger_and_wait(s)
    time.sleep(5)  # let incidents / subscriptions / notify fan out
    return {"step": "break", "alter": alter, "columns_now": s.columns_of(BREAK_TABLE), "dag_run": run,
            "mv_group_plan": s.try_get(f"/api/v1/mv_groups/groups/{GROUP_NAME}/plan"),
            "incidents": open_incidents(s), "subscription_inbox": inbox(s, SUBSCRIBER)}


def cmd_fix(s: Scenario) -> dict[str, Any]:
    cols = s.columns_of(BREAK_TABLE)
    if BROKEN_COL in cols and BREAK_COL not in cols:
        q = s.sql(f"ALTER TABLE {BREAK_TABLE} RENAME COLUMN {BROKEN_COL} TO {BREAK_COL}", user=DE_ADMIN)
        alter: dict[str, Any] = {"sql": f"ALTER TABLE {BREAK_TABLE} RENAME COLUMN {BROKEN_COL} TO {BREAK_COL}",
                                 "query_id": q["query_id"]}
    else:
        alter = {"skipped": f"{BREAK_TABLE} already has {BREAK_COL}"}
    did = _dag_id(s)
    runs = s.items(s.get(f"/api/v1/dags/runs?dag_id={did}&limit=5"))
    last = runs[0] if runs else None
    how: dict[str, Any]
    if last and last["state"] in ("failed", "held"):
        res = s.api(DE).call("POST", f"/api/v1/dags/runs/{last['run_id']}/retry_failed", {})
        how = {"retry_failed": str(last["run_id"]), "retried_nodes": res.get("retried")}
        run = summarize_run(s.wait_dag_run(str(last["run_id"])))
    else:
        how = {"new_run": True, "reason": f"last run is {last['state'] if last else 'missing'}"}
        run = trigger_and_wait(s)
    time.sleep(5)
    return {"step": "fix", "alter": alter, "how": how, "dag_run": run, "incidents": open_incidents(s),
            "subscription_inbox": inbox(s, SUBSCRIBER)}


# ---------------------------------------------------------------- status
def _acme(fqn: str | None) -> bool:
    roots = (f"{CAT}.{SCH}", f"{CAT}.{SRC}")
    return bool(fqn) and (fqn in roots or fqn.startswith(tuple(r + "." for r in roots)))


def open_incidents(s: Scenario) -> list[dict[str, Any]]:
    rows = s.items(s.get("/api/v1/incidents?status=active&limit=500"))
    return [{k: r.get(k) for k in ("id", "kind", "fqn", "severity", "status", "title", "opened_at", "last_seen_at")}
            for r in rows if _acme(r.get("fqn")) or "acme" in str(r.get("title") or "")]


def inbox(s: Scenario, user: str) -> list[dict[str, Any]]:
    rows = s.items(s.get("/api/v1/notify/inbox", user))
    return [{k: r.get(k) for k in ("id", "title", "severity", "created_at", "read_at")} for r in rows][:20]


def _http_json(url: str) -> Any:
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return json.loads(resp.read() or b"null")
    except (urllib.error.URLError, ValueError) as e:
        return {"error": str(e)}


def sink_messages() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for ch in ("acme-data-eng", "acme-finance"):
        res = _http_json(f"{SINK_HOST}/messages?channel={ch}")
        items = res.get("items", []) if isinstance(res, dict) else []
        latest = []
        for m in items[-8:]:
            body = m.get("body") if isinstance(m.get("body"), dict) else {}
            latest.append({"id": m.get("id"), "kind": body.get("kind"), "title": body.get("title"),
                           "received_at": datetime.fromtimestamp(m["received_at"], UTC).isoformat(timespec="seconds")})
        out[ch] = {"total": len(items), "latest": latest}
    return out


def mailpit_messages() -> dict[str, Any]:
    res = _http_json(f"{MAILPIT_HOST}/api/v1/messages?limit=200")
    msgs = res.get("messages", []) if isinstance(res, dict) else []
    hits = [m for m in msgs if any(str(t.get("Address", "")).endswith("@acme.example") for t in m.get("To") or [])]
    return {"total": len(hits), "latest": [
        {"to": [t.get("Address") for t in m.get("To") or []], "subject": m.get("Subject"), "created": m.get("Created")}
        for m in hits[:8]]}


def cmd_status(s: Scenario) -> dict[str, Any]:
    did = _dag_id(s)
    runs = s.items(s.get(f"/api/v1/dags/runs?dag_id={did}&limit=1"))
    last = summarize_run(s.get(f"/api/v1/dags/runs/{runs[0]['run_id']}")) if runs else None
    mvs = {}
    for n in MV_NAMES:
        m = s.try_get(f"/api/v1/managed_mv/mvs/{fq(SCH, n)}")
        if m is None:
            continue
        stale = s.try_get(f"/api/v1/managed_mv/mvs/{m['id']}/staleness") or {}
        lr = m.get("last_refresh") or {}
        mvs[n] = {"team": m.get("team"), "live_version": m.get("live_version"), "physical": m.get("physical_fqn"),
                  "last_refreshed_at": m.get("last_refreshed_at"), "last_refresh_state": lr.get("state"),
                  "last_refresh_error": (lr.get("error") or None) and str(lr["error"])[:300],
                  "stale": stale.get("stale"), "depends_on": m.get("depends_on")}
    slas = [{k: x.get(k) for k in ("fqn", "kind", "state", "last_updated_at", "due_at", "breached_since",
                                   "max_age_minutes", "deadline_time")}
            for x in s.items(s.get("/api/v1/freshness_sla/status")) if _acme(x.get("fqn"))]
    breaches = [b for b in s.items(s.get("/api/v1/freshness_sla/breaches")) if _acme(b.get("fqn"))][:10]
    outbox = [o for o in s.items(s.get("/api/v1/notify/outbox?limit=500"))
              if _acme((o.get("payload") or {}).get("fqn"))]
    by_status: dict[str, int] = {}
    for o in outbox:
        by_status[o["status"]] = by_status.get(o["status"], 0) + 1
    sched = s.items(s.get(f"/api/v1/schedules/schedules?target_type=dag&target_id={did}"))
    checks = [{k: c.get(k) for k in ("fqn", "checks", "last_status", "pass_rate_30d", "failing")}
              for c in s.items(s.get(f"/api/v1/quality_checks/summary?fqn={fq(SCH, 'stg_orders')}"))
              + s.items(s.get(f"/api/v1/quality_checks/summary?fqn={fq(SCH, 'stg_lineitem')}"))]
    impact = s.try_get(f"/api/v1/impact_analysis/{fq(SCH, 'supplier_scorecard')}?depth=5") or {}
    affected = s.try_get(f"/api/v1/workload_classifier/affected?table={EXEC}")
    sim = s.api(SUBSCRIBER).call("POST", "/api/v1/subscriptions/simulate",
                                 {"fqn": fq(SCH, "supplier_scorecard"), "kind": "refresh_failed"})
    return {
        "step": "status",
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "last_dag_run": last,
        "schedule": [{"name": x["name"], "cron": x["cron"], "timezone": x["timezone"], "enabled": x["enabled"],
                      "next_run_at": x.get("next_run_at"), "last_state": x.get("last_state")} for x in sched],
        "mv_group": {"plan": s.try_get(f"/api/v1/mv_groups/groups/{GROUP_NAME}/plan"),
                     "status": s.try_get(f"/api/v1/mv_groups/groups/{GROUP_NAME}/status")},
        "mvs": mvs,
        "open_incidents": open_incidents(s),
        "sla_status": slas,
        "sla_breaches": breaches,
        "quality_checks": checks,
        "notify_outbox_acme": {"by_status": by_status, "latest": [
            {"id": o["id"], "channel_id": o.get("channel_id"), "recipient": o.get("recipient"), "status": o["status"],
             "kind": (o.get("payload") or {}).get("kind"), "title": (o.get("payload") or {}).get("title")}
            for o in outbox[:12]]},
        "webhook_sink": sink_messages(),
        "mailpit": mailpit_messages(),
        "subscriptions": {
            "fiona_subs": s.items(s.get("/api/v1/subscriptions/mine", SUBSCRIBER)),
            "simulate_supplier_scorecard_failure": sim,
            "fiona_inbox": inbox(s, SUBSCRIBER),
        },
        "impact_of_supplier_scorecard": {
            "downstream": [{k: d.get(k) for k in ("fqn", "kind", "distance", "team", "owner", "queries_7d")}
                           for d in impact.get("downstream") or []],
            "consumers": impact.get("consumers"), "owners": impact.get("owners")},
        "workload_affected_by_exec_kpi": affected,
    }


# ---------------------------------------------------------------- main
def _default(o: Any) -> Any:
    if isinstance(o, datetime):
        return o.isoformat()
    return str(o)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=["setup", "run", "break", "fix", "status"])
    ap.add_argument("--api", default="http://localhost:8700")
    ap.add_argument("--timeout", type=float, default=900.0, help="seconds to wait for a run")
    args = ap.parse_args(argv)
    s = Scenario(args.api, args.timeout)
    fn = {"setup": cmd_setup, "run": cmd_run, "break": cmd_break, "fix": cmd_fix, "status": cmd_status}[args.command]
    try:
        out = fn(s)
    except ApiError as e:
        print(json.dumps({"step": args.command, "error": str(e), "actions": s.log}, indent=2, default=_default))
        return 1
    print(json.dumps(out, indent=2, default=_default))
    if args.command == "run":
        return 0 if out["dag_run"]["state"] == "succeeded" else 1
    if args.command == "setup":
        return 0 if out["bootstrap_run"]["state"] == "succeeded" else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
