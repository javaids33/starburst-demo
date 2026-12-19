"""Unit tests: window grouping, status board, app detail (FakeDb, no database)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from console_api.features.workload_impact import worker
from console_api.features.workload_impact.router import board_status
from console_api.features.workload_impact.worker import ANOMALY_CODE, dedup_key, group_windows
from console_api.testing import FakeDb, app_client

FEATS = ["incidents", "workload_classifier", "workload_impact"]


def row(qid: str, minute: int, app: str = "sales", code: str = "TABLE_NOT_FOUND", wt: str = "dashboard", **kw: Any):
    base = {
        "query_id": qid, "end_time": datetime(2026, 1, 1, 10, minute, 5, tzinfo=UTC), "user_name": "alice",
        "tables": ["iceberg.s.t"], "fingerprint": "fp1", "app_name": app, "workload_type": wt, "error_code": code,
    }
    base.update(kw)
    return base


def test_group_windows_counts_users_tables_and_bins():
    ws = group_windows([row("a", 1), row("b", 14, user_name="bob", tables=["iceberg.s.u"]), row("c", 16)])
    by_start = {w["window_start"].minute: w for w in ws}
    assert set(by_start) == {0, 15}
    w0 = by_start[0]
    assert w0["failures"] == 2 and w0["users"] == {"alice", "bob"}
    assert w0["tables"] == {"iceberg.s.t", "iceberg.s.u"} and w0["sample_query_id"] == "b"
    assert w0["fingerprints"] == {"fp1"}


def test_group_windows_separates_errors_and_marks_prod():
    ws = group_windows([row("a", 1), row("b", 2, code="X", wt="prod_app")])
    assert len(ws) == 2
    assert {w["error_code"]: w["workload_type"] for w in ws} == {"TABLE_NOT_FOUND": "dashboard", "X": "prod_app"}


def test_anomaly_windows_have_no_fingerprints():
    ws = group_windows([row("a", 1, code=ANOMALY_CODE)], anomaly=True)
    assert ws[0]["fingerprints"] == set()


def test_board_status_and_dedup_key():
    assert board_status(0, 0) == "green"
    assert board_status(3, 0) == "amber"
    assert board_status(3, 1) == "red"
    assert board_status(0, 1) == "red"
    assert dedup_key("sales", "X") == "wi:sales:X"


async def test_status_board_colours_and_order():
    db = (
        FakeDb()
        .when(
            "FROM query_events_completed",
            [
                {"app_name": "ok", "workload_type": "dashboard", "queries": 5, "failures": 0, "last_query_at": None},
                {"app_name": "flaky", "workload_type": "dashboard", "queries": 5, "failures": 1, "last_query_at": None},
                {"app_name": "bad", "workload_type": "prod_app", "queries": 5, "failures": 3, "last_query_at": None},
            ],
        )
        .when(
            "FROM incidents_open",
            [{"id": 9, "severity": "critical", "title": "bad failing: X", "detail": {"app_name": "bad"},
              "dedup_key": "wi:bad:X", "status": "open", "count": 3}],
        )
    )
    async with app_client(FEATS, db=db, run_migrations=False) as c:
        r = await c.get("/api/v1/workload_impact/status-board")
    assert r.status_code == 200, r.text
    body = r.json()
    assert [(a["app_name"], a["status"]) for a in body["items"]] == [
        ("bad", "red"), ("flaky", "amber"), ("ok", "green"),
    ]
    assert body["total"] == 3 and body["items"][0]["incidents"][0]["id"] == 9


async def test_app_detail_404_and_ok():
    async with app_client(FEATS, db=FakeDb(), run_migrations=False) as c:
        assert (await c.get("/api/v1/workload_impact/apps/nope")).status_code == 404
    db = (
        FakeDb()
        .when("FROM workload_impact_windows", [{"app_name": "a", "error_code": "X", "failures": 2}])
        .when("FROM incidents_open", [])
        .when("FROM query_events_completed", [{"queries": 4, "failures": 2}])
    )
    async with app_client(FEATS, db=db, run_migrations=False) as c:
        r = await c.get("/api/v1/workload_impact/apps/a")
    assert r.status_code == 200 and r.json()["status"] == "amber" and r.json()["failures_last_hour"] == 2


def test_stale_reads_match_versioned_tables_and_narrow_tables():
    from console_api.features.workload_impact.worker import STALE_CODE, norm_table, stale_reads

    assert norm_table("Iceberg.Acme.exec_kpi__v6") == "iceberg.acme.exec_kpi"
    rows = [
        row("a", 1, app="exec.dash", tables=["iceberg.acme.exec_kpi__v6", "iceberg.acme.other"]),
        row("b", 2, app="fine", tables=["iceberg.acme.other"]),
    ]
    out = stale_reads(rows, {"iceberg.acme.exec_kpi"})
    assert [r["query_id"] for r in out] == ["a"]
    assert out[0]["tables"] == ["iceberg.acme.exec_kpi__v6"] and out[0]["error_code"] == STALE_CODE
    ws = group_windows(out, anomaly=True)
    assert ws[0]["app_name"] == "exec.dash" and ws[0]["error_code"] == STALE_CODE and ws[0]["fingerprints"] == set()


def test_group_windows_falls_back_to_sql_tables_for_analysis_failures():
    r = row(
        "a", 1, tables=[], code="COLUMN_NOT_FOUND",
        sql="WITH c AS (SELECT 1 x) SELECT nope FROM accept_s3_impact_1 JOIN iceberg.other.t2 ON true JOIN c ON true",
        catalog="iceberg", schema_name="accept_s3",
    )
    ws = group_windows([r])
    assert ws[0]["tables"] == {"iceberg.accept_s3.accept_s3_impact_1", "iceberg.other.t2"}


def test_stale_cleared_when_versioned_tables_are_fresh_again():
    read = ["iceberg.acme.exec_kpi", "iceberg.acme.exec_kpi__v7"]
    assert not worker.stale_cleared(read, {"iceberg.acme.exec_kpi"})
    assert not worker.stale_cleared(read, {"iceberg.acme.exec_kpi__v8"})
    assert worker.stale_cleared(read, {"iceberg.acme.other"})
    assert worker.stale_cleared(read, set())
    assert not worker.stale_cleared([], set())  # nothing known about what was read: keep the quiet-period rule
