"""Unit tests for cleanup_test_data: name rules, schema selection, the dry-run/apply plan (fake DB, no stack)."""

from __future__ import annotations

import re
from typing import Any

import cleanup_test_data as c


def m(rx: str, s: str) -> bool:
    return re.search(rx, s, re.IGNORECASE) is not None


def test_name_rules_keep_demo_and_acme() -> None:
    for keep in ("acme", "acme_src", "demo_wf", "demo", "kpi", "marts", "stg", "tpch_raw", "sales_mart", "dbt_shared"):
        assert not c.is_test_name(keep), keep
    for drop in ("accept_s1", "scratch_catalog_explorer", "test_x", "team_accept_s1_selfsvc", "accept_s6_tune"):
        assert c.is_test_name(drop), drop


def test_segment_rule_spares_dbt_test_jobs() -> None:
    assert m(c.SEG_RE, "mv.iceberg.accept_s2.accept_s2_cron_mv")
    assert m(c.SEG_RE, "iceberg_maintenance.iceberg.team_accept_s1_selfsvc.ss_maint.expire")
    assert m(c.SEG_RE, "iceberg.scratch_managed_mv_api.t")
    assert not m(c.SEG_RE, "dbt.shared_dbt.test.not_null_fct_orders_orderkey")
    assert not m(c.SEG_RE, "dbt.shared_dbt.test.accepted_values_fct_orders_status")
    assert not m(c.SEG_RE, "iceberg.acme.orders")


def test_users_teams_sources() -> None:
    assert m(c.USER_RE, "accept_s3_cb_a_17c1df") and not m(c.USER_RE, "eve.etl")
    assert not m(c.USER_RE, "admin") and not m(c.USER_RE, "console")
    for t in ("accept_s2_team_a", "acceptance-tests", "test", "test_team"):
        assert m(c.TEAM_RE, t), t
    for t in ("platform", "data-eng", "analytics", "sales-ops"):
        assert not m(c.TEAM_RE, t), t
    for s in ("accept-s3-bi", "console-acceptance", "superset-accept-s8", "console-acceptance-consumer"):
        assert m(c.SRC_RE, s), s
    for s in ("tableau", "airflow", "trino-cli", "console-managed_mv", "dbt"):
        assert not m(c.SRC_RE, s), s
    assert m(c.TBL_RE, "iceberg.accept_s1.t") and not m(c.TBL_RE, "iceberg.acme.t")


def test_schema_selection_protects_kept_schemas() -> None:
    got = c.test_schemas(["acme", "acme_src", "accept_s1", "scratch_x", "kpi", "demo_wf", "test_a", "team_accept_s1_selfsvc",
                          "finance_mart", "tpch_raw", "information_schema"])
    assert got == ["accept_s1", "scratch_x", "team_accept_s1_selfsvc", "test_a"]
    assert c.is_protected_schema("demo_anything") and c.is_protected_schema("acme")


class FakeDb:
    def __init__(self, tables: set[str]) -> None:
        self.tables = tables
        self.executed: list[str] = []

    def table_exists(self, table: str) -> bool:
        return table in self.tables

    def count(self, sql: str, params: dict[str, Any]) -> int:
        return 2

    def execute(self, sql: str, params: dict[str, Any]) -> int:
        self.executed.append(sql)
        return 3

    def column(self, sql: str, params: dict[str, Any]) -> list[Any]:
        return [7, 8] if "incidents" in sql else []


class FakeApi:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def call(self, method: str, path: str) -> None:
        self.calls.append((method, path))


def test_count_plan_skips_missing_tables_and_is_read_only() -> None:
    db = FakeDb({"incidents_incidents", "jobs_jobs", "teams_teams"})
    rep = c.count_plan(db, {"accept_s1": 5, "accept_s2": 4})
    kinds = {k for k, _, _ in rep.rows}
    assert {"jobs", "teams", "incidents to resolve", "query events to mark internal"} <= kinds
    assert "DAGs" not in kinds
    assert {k: n for k, n, _ in rep.rows}["iceberg tables/views in them"] == 9
    assert db.executed == []


def test_apply_resolves_incidents_via_api_and_marks_events_first() -> None:
    db = FakeDb({"incidents_incidents", "jobs_jobs"})
    api = FakeApi()
    rep = c.apply_db(db, api)  # type: ignore[arg-type]
    assert [p for _, p in api.calls] == [
        "/api/v1/incidents/7/resolve?resolution=test%20data%20cleanup",
        "/api/v1/incidents/8/resolve?resolution=test%20data%20cleanup",
    ]
    assert db.executed[0].startswith("UPDATE query_events SET internal = true")
    assert any(s.startswith("DELETE FROM jobs_jobs") for s in db.executed)
    assert {k: n for k, n, _ in rep.rows}["incidents resolved"] == 2


def test_delete_order_children_before_parents() -> None:
    order = [op.table for op in c.DELETE_OPS]
    assert order.index("schedules_schedules") < order.index("jobs_jobs")
    assert order.index("teams_members") < order.index("teams_teams")
    assert order.index("lineage_edges") < order.index("lineage_nodes")
