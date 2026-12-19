# ruff: noqa: E501
"""platform_metrics unit tests, part 1: client, histograms, rollup, query-plane metrics (FakeDb, no database)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from console_api.features.platform_metrics import catalog, client, hist, qplane, rollup
from console_api.features.platform_metrics.common import bucket_of, clamp_days, label, reduce_by, team_map
from console_api.testing import FakeDb, make_ctx

T0 = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def hr(n: int) -> datetime:
    return T0 + timedelta(hours=n)


def ev(**kw: Any) -> dict[str, Any]:
    base = {"query_id": "q1", "user_name": "Ana", "source": "tableau", "user_agent": "Trino JDBC Driver/468", "state": "FINISHED", "end_time": hr(0),
            "resource_group": "adhoc", "queued_s": 0.5, "analysis_s": 0.1, "planning_s": 0.2, "execution_s": 2.0, "cpu_s": 3.0, "wall_s": 2.8,
            "physical_input_bytes": 1000, "physical_input_rows": 100, "output_rows": 10, "written_bytes": 0, "written_rows": 0,
            "spilled_bytes": 0, "peak_total_memory_bytes": 2048, "groups": ["analysts"], "tables": ["iceberg.s.t"], "fingerprint": "fp1",
            "sql": "SELECT 1", "output_table": None, "error_code": None, "error_type": None, "failure_message": None}
    return base | kw


# ------------------------------------------------------------------------------------------ client
@pytest.mark.parametrize(("ua", "want"), [
    ("Trino JDBC Driver/468", ("trino-jdbc", "468")),
    ("trino-jdbc/479", ("trino-jdbc", "479")),
    ("Trino Python Client/0.341.0", ("trino-python-client", "0.341.0")),
    ("trino-cli/484 os=Linux arch=amd64", ("trino-cli", "484")),
    ("python-httpx/0.29.0", ("python-httpx", "0.29.0")),
    ("console-tests", ("console", "")),
    ("SomeTool/1.2 extra", ("sometool", "1.2")),
    (None, ("unknown", "")),
])
def test_driver_of(ua, want):
    assert client.driver_of(ua) == want


@pytest.mark.parametrize(("src", "ua", "want"), [
    ("Tableau Desktop 2024", None, "tableau"), ("console-editor", None, "console/editor"), ("console", None, "console"),
    ("dbt-run", None, "dbt"), ("", "trino-cli/484", "trino-cli"), ("", None, "unknown"), ("my-etl", None, "my-etl"),
])
def test_tool_of(src, ua, want):
    assert client.tool_of(src, ua) == want


def test_tool_family_and_major():
    assert client.tool_family("console/editor") == "trino-console" and client.tool_family("tableau") == "tableau"
    assert client.major("0.341.0") == "0.341" and client.major("484") == "484" and client.major("") == ""


# ------------------------------------------------------------------------------------------ hist
def test_bucket_and_quantile():
    assert hist.bucket_of(0) == 0 and hist.bucket_of(0.0005) == 0 and hist.bucket_of(0.3) == 5 and hist.bucket_of(99999) == hist.N_BUCKETS - 1
    counts = hist.merge([(hist.bucket_of(0.001), 90), (hist.bucket_of(30), 9), (hist.bucket_of(300), 1)])
    assert hist.quantile(counts, 0.5) <= 0.001
    assert 10 < hist.quantile(counts, 0.95) <= 30
    assert 120 < hist.quantile(counts, 0.995) <= 300
    assert hist.quantile({}, 0.5) is None


# ------------------------------------------------------------------------------------------ rollup
def test_classify_variants():
    assert rollup.classify(ev()) == "finished"
    assert rollup.classify(ev(state="FAILED", error_code="USER_CANCELED")) == "canceled"
    assert rollup.classify(ev(state="FAILED", error_code="PERMISSION_DENIED", error_type="USER_ERROR")) == "denied"
    assert rollup.classify(ev(state="FAILED", error_code="X", failure_message="Access Denied: Cannot select")) == "denied"
    assert rollup.classify(ev(state="FAILED", error_code="TABLE_NOT_FOUND", error_type="USER_ERROR")) == "user_error"
    assert rollup.classify(ev(state="FAILED", error_code="GENERIC_INTERNAL_ERROR", error_type="INTERNAL_ERROR")) == "system_error"


def test_aggregate_counts_hours_users_and_tools():
    rows = [ev(), ev(query_id="q2", end_time=hr(0) + timedelta(minutes=5)), ev(query_id="q3", end_time=hr(1)),
            ev(query_id="q4", state="FAILED", error_code="PERMISSION_DENIED", error_type="USER_ERROR", failure_message="Access Denied: x"),
            ev(query_id="q5", state="FAILED", error_code="USER_CANCELED", error_type="USER_ERROR")]
    a = rollup.aggregate(rows)
    key = (hr(0), "ana", "tableau", "trino-jdbc", "468", "adhoc")
    h = a.hourly[key]
    assert h["queries"] == 4 and h["finished"] == 2 and h["failed"] == 1 and h["denied"] == 1 and h["canceled"] == 1
    assert h["cpu_s"] == 12.0 and h["scan_bytes"] == 4000 and h["out_rows"] == 40 and h["queued_s"] == 2.0
    assert (hr(1), "ana", "tableau", "trino-jdbc", "468", "adhoc") in a.hourly
    assert a.errors[(hr(0), "PERMISSION_DENIED", "USER_ERROR")] == 1 and (hr(0), "USER_CANCELED", "USER_ERROR") in a.errors
    assert a.groups[(hr(0), "analysts")]["queries"] == 4
    assert a.tables[(hr(0), "iceberg.s.t", "ana")]["reads"] == 4
    assert len(a.denials) == 1 and a.denials[0]["tables"] == ["iceberg.s.t"]
    fp = a.fps[(hr(0).date(), "fp1")]
    assert fp["runs"] == 5 and fp["users"] == {"ana"} and fp["tools"] == {"tableau"}


def test_aggregate_histograms_writes_spill_and_memory():
    big = 512 * 1024 * 1024
    rows = [ev(queued_s=0.0004), ev(query_id="w", output_table="iceberg.s.out", written_bytes=500, written_rows=5, tables=[], fingerprint=None),
            ev(query_id="m", spilled_bytes=77, peak_total_memory_bytes=big)]
    a = rollup.aggregate(rows)
    assert a.hist[(hr(0), "queue", hist.bucket_of(0.0004))] == 1 and a.hist[(hr(0), "queue", hist.bucket_of(0.5))] == 2
    assert a.tables[(hr(0), "iceberg.s.out", "ana")] == {"reads": 0, "writes": 1, "written_bytes": 500, "written_rows": 5}
    h = next(iter(a.hourly.values()))
    assert h["spill_events"] == 1 and h["spilled_bytes"] == 77 and h["peak_mem_max"] == big
    assert [m["query_id"] for m in a.memory] == ["m"]


def test_norm_fqn_skips_system_and_meta():
    assert rollup.norm_fqn("Iceberg.S.T$snapshots") == "iceberg.s.t"
    assert rollup.norm_fqn("system.runtime.queries") is None and rollup.norm_fqn("iceberg.information_schema.tables") is None
    assert rollup.norm_fqn('a."b".c') is None and rollup.norm_fqn("a.b") is None


def test_aggregate_internal_uses_feature_tag():
    r = ev(internal=True, client_tags=["console", "feature:gov_inventory"], source="console-internal", wall_s=2.0)
    out = rollup.aggregate_internal([r, ev(internal=False)])
    assert list(out) == [(hr(0), "gov_inventory")] and out[(hr(0), "gov_inventory")]["queries"] == 1


def test_additive_upsert_sql():
    sql = rollup.additive_upsert("t", ("a", "b"), ("n",), ("m",))
    assert "ON CONFLICT (a, b) DO UPDATE SET n = t.n + EXCLUDED.n, m = GREATEST(t.m, EXCLUDED.m)" in sql and sql.count("%s") == 4


async def test_store_writes_in_one_transaction_and_skips_empty():
    db = FakeDb()
    await rollup.store(db, rollup.aggregate([]))
    assert db.executed == []
    await rollup.store(db, rollup.aggregate([ev(), ev(query_id="d", state="FAILED", error_code="PERMISSION_DENIED")]))
    sqls = " ".join(s for s, _ in db.executed)
    for t in ("platform_metrics_hourly", "platform_metrics_errors", "platform_metrics_hist", "platform_metrics_groups", "platform_metrics_tables",
              "platform_metrics_fingerprints", "platform_metrics_denials"):
        assert t in sqls, t


# ------------------------------------------------------------------------------------------ common
def test_windows_and_labels():
    assert bucket_of(1) == "hour" and bucket_of(7) == "day" and clamp_days(None) == 7 and clamp_days(9999) == 400
    assert label(datetime(2026, 1, 2, 3), "hour") == "2026-01-02 03:00" and label(datetime(2026, 1, 2, 3), "day") == "2026-01-02"


def test_reduce_by_team():
    rows = [{"user_name": "a", "n": 1}, {"user_name": "b", "n": 2}, {"user_name": "c", "n": 4}]
    out = {r["key"]: r for r in reduce_by(rows, lambda r: "x" if r["user_name"] != "c" else "y", ("n",))}
    assert out["x"]["n"] == 3 and out["x"]["members"] == 2 and out["y"]["n"] == 4


async def test_team_map_falls_back_to_view_and_unassigned():
    db = FakeDb().when("teams_user_team", [{"user_name": "ana", "team_name": "analytics"}])
    m = await team_map(make_ctx(db=db), ["ana", "zed"])
    assert m == {"ana": "analytics", "zed": "Unassigned"}


# ------------------------------------------------------------------------------------------ query plane shapes
def test_failure_rate_excludes_cancels_from_denominator():
    rows = [{"t": datetime(2026, 12, 1), "queries": 100, "failed": 8, "canceled": 20, "user_errors": 6, "system_errors": 2, "denied": 0}]
    r = qplane.shape_failure(rows, [{"error_code": "X", "error_type": "USER_ERROR", "n": 6}], "day")
    assert r["totals"]["rate"] == 0.1 and r["series"][0]["t"] == "2026-12-01" and r["top_errors"][0]["n"] == 6


def test_queue_percentiles_from_histogram():
    rows = [{"t": datetime(2026, 12, 1), "bucket": 0, "n": 98}, {"t": datetime(2026, 12, 1), "bucket": hist.bucket_of(60), "n": 2}]
    r = qplane.shape_percentiles(rows, "day")
    assert r["overall"]["p50"] <= 0.001 and 30 < r["overall"]["p99"] <= 60 and r["series"][0]["n"] == 100


def test_plan_vs_exec_means_and_share():
    r = qplane.shape_plan_exec([{"t": datetime(2026, 12, 1), "queries": 10, "queued_s": 5, "analysis_s": 1, "planning_s": 2, "execution_s": 30}], "day")
    assert r["overall"] == {"queued_s": 0.5, "planning_s": 0.3, "execution_s": 3.0, "planning_share": round(0.3 / 3.3, 6)}


def test_cost_shape_ranks_by_cpu_with_shares():
    r = qplane.shape_cost([{"key": "a", "queries": 1, "cpu_s": 30.0, "scan_bytes": 10}, {"key": "b", "queries": 3, "cpu_s": 90.0, "scan_bytes": 30}], "user")
    assert [x["key"] for x in r["rows"]] == ["b", "a"] and r["rows"][0]["cpu_share"] == 0.75 and r["rows"][1]["cpu_hours"] == round(30 / 3600, 3)


async def test_cost_by_team_groups_users_through_the_team_map():
    db = FakeDb().when("FROM platform_metrics_hourly", [{"user_name": "ana", "queries": 2, "cpu_s": 10.0, "scan_bytes": 5},
                                                        {"user_name": "bo", "queries": 1, "cpu_s": 5.0, "scan_bytes": 5}])
    db.when("teams_user_team", [{"user_name": "ana", "team_name": "analytics"}, {"user_name": "bo", "team_name": "analytics"}])
    r = await qplane.cost_by_dim(make_ctx(db=db), T0, "day", dim="team")
    assert r["rows"][0]["key"] == "analytics" and r["rows"][0]["cpu_s"] == 15.0 and r["rows"][0]["members"] == 2


async def test_cost_by_group_reads_group_rollup():
    db = FakeDb().when("platform_metrics_groups", [{"key": "analysts", "queries": 2, "cpu_s": 4.0, "scan_bytes": 1}])
    r = await qplane.cost_by_dim(make_ctx(db=db), T0, "day", dim="group")
    assert r["dim"] == "group" and r["rows"][0]["key"] == "analysts"


def test_scan_efficiency_orders_by_bytes_per_returned_row():
    def mk(k, b, o):
        return {"key": k, "queries": 1, "scan_bytes": b, "scan_rows": b // 10, "out_rows": o}
    r = qplane.shape_scan([mk("a", 1000, 10), mk("b", 1000, 1)], [mk("t", 5, 5)])
    assert r["by_user"][0]["key"] == "b" and r["by_user"][0]["bytes_per_row_returned"] == 1000.0 and r["overall_bytes_per_row_returned"] == round(2000 / 11, 6)


async def test_write_footprint_by_table_and_team():
    db = FakeDb().when("GROUP BY 1 ORDER BY 3 DESC", [{"fqn": "iceberg.s.o", "writes": 2, "written_bytes": 900, "written_rows": 9, "writers": 1}])
    db.when("SELECT user_name, sum\\(writes\\)", [{"user_name": "ana", "writes": 2, "written_bytes": 900, "written_rows": 9}])
    db.when("teams_user_team", [{"user_name": "ana", "team_name": "analytics"}])
    r = await qplane.write_footprint(make_ctx(db=db), T0, "day")
    assert r["by_table"][0]["written_bytes"] == 900 and r["by_team"][0] == {"team": "analytics", "writes": 2, "written_bytes": 900, "written_rows": 9}


def test_heat_shape_lists_biggest_dormant_first():
    ov = {"total": 3, "counts": {"hot": 1, "dormant": 2}, "bytes": {"hot": 1, "dormant": 30}, "history_days": 90, "top_hot": [{"fqn": "a"}]}
    rows = [{"fqn": "x", "rating": "dormant", "storage_bytes": 10}, {"fqn": "y", "rating": "dormant", "storage_bytes": 20}, {"fqn": "z", "rating": "hot", "storage_bytes": 99}]
    r = qplane.shape_heat(ov, rows)
    assert [d["fqn"] for d in r["dead"]] == ["y", "x"] and r["dead_bytes"] == 30


async def test_table_heat_unavailable_without_dataset_heat():
    r = await qplane.table_heat(make_ctx(), T0, "day")
    assert r["available"] is False


def test_view_usage_shape():
    r = qplane.shape_views([{"view": "v1", "base_tables": ["b", "a"], "reads": 5, "users": 2}, {"view": "v2", "base_tables": ["a"], "reads": 0, "users": 0}],
                           [{"table": "a", "views": 2, "reads": 5}], 40)
    assert r["views"][0]["base_tables"] == ["a", "b"] and r["unread_views_in_top"] == 1 and r["total_views"] == 40


async def test_view_usage_degrades_when_lineage_missing():
    db = FakeDb().when("lineage_edges", error=RuntimeError("relation does not exist"))
    r = await qplane.view_usage(make_ctx(db=db), T0, "day")
    assert r["available"] is False


@pytest.mark.parametrize(("runs", "cpu", "scan", "users", "want"), [
    (25, 6, 0, 1, "materialized view"), (30, 0.1, 100 * 1024 * 1024, 1, "materialized view"), (12, 0.2, 10, 3, "result cache"),
    (60, 0.2, 10, 1, "result cache"), (12, 0.2, 10, 1, "watch"), (6, 9, 9, 5, "watch"),
])
def test_recommend(runs, cpu, scan, users, want):
    assert qplane.recommend(runs, cpu, scan, users) == want


def test_repeated_shape_saved_cpu_and_users():
    rows = [{"fingerprint": "f", "runs": 10, "cpu_s": 100.0, "wall_s": 1.0, "scan_bytes": 1000, "sample_sql": "SELECT 1"}]
    r = qplane.shape_repeats(rows, {"f": {"users": {"a", "b"}, "tools": {"x"}, "tables": {"t"}}})
    row = r["rows"][0]
    assert row["saved_cpu_s"] == 90.0 and row["avg_cpu_s"] == 10.0 and row["n_users"] == 2 and row["recommendation"] == "result cache"


def test_adoption_groups_console_features_and_driver_versions():
    tools = [{"tool": "tableau", "user_name": "a", "queries": 60}, {"tool": "console/editor", "user_name": "a", "queries": 20}, {"tool": "console/dags", "user_name": "b", "queries": 20}]
    drivers = [{"driver": "trino-jdbc", "driver_version": "468", "user_name": "a", "queries": 5}, {"driver": "trino-jdbc", "driver_version": "468", "user_name": "b", "queries": 3},
               {"driver": "trino-python-client", "driver_version": "0.341.0", "user_name": "a", "queries": 9}]
    trend = [{"t": datetime(2026, 12, 1), "tool": "tableau", "queries": 60}]
    r = qplane.shape_adoption(tools, drivers, trend, "day")
    assert r["tools"][0] == {"tool": "tableau", "queries": 60, "users": 1, "share": 0.6} and r["tools"][1]["tool"] == "trino-console" and r["tools"][1]["users"] == 2
    assert {"driver": "trino-jdbc", "version": "468", "queries": 8, "users": 2} in r["drivers"]
    assert any(d["driver"] == "trino-python-client" and d["version"] == "0.341" for d in r["drivers"])


def test_memory_pressure_pct_of_heap_and_spill():
    r = qplane.shape_memory([{"t": datetime(2026, 12, 1), "peak": 500, "spills": 2, "spilled": 70}], [], 1000, "day")
    assert r["series"][0]["pct_of_heap"] == 0.5 and r["spill_events"] == 2 and r["peak_mem_bytes"] == 500


async def test_a_failing_metric_reports_an_error_and_the_rest_still_render():
    db = FakeDb().when("platform_metrics_errors", error=RuntimeError("boom"))
    out = await qplane.query_plane(make_ctx(db=db), 7)
    assert out["metrics"]["failure_rate"]["error"] == "boom" and "series" in out["metrics"]["queue_wait"]
    assert set(out["metrics"]) == set(catalog.for_tab("query")) and out["window"]["bucket"] == "day"
