# ruff: noqa: E501
"""platform_metrics unit tests, part 2: capacity, governance, cross-plane, seeded backfill, audit, worker, HTTP."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from console_api.features.platform_metrics import (
    apilog,
    audit,
    capacity,
    catalog,
    cplane,
    gplane,
    hist,
    qplane,
    worker,
    xplane,
)
from console_api.features.platform_metrics.common import label
from console_api.testing import FakeDb, app_client, make_ctx

T0 = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def hr(n: int) -> datetime:
    return T0 + timedelta(hours=n)


def cap_row(i: int, **kw: Any) -> dict[str, Any]:
    base = {"hour": hr(i), "nodes_min": 3, "nodes_max": 3, "nodes_avg": 3.0, "cpu_avg": 0.4, "cpu_max": 0.5, "heap_used_max": 40, "heap_used_avg": 30,
            "heap_max": 100, "running_avg": 5.0, "running_max": 6, "queued_avg": 0.0, "queued_max": 0, "node_joins": 0, "node_leaves": 0, "simulated": False}
    return base | kw


# ------------------------------------------------------------------------------------------ capacity plane
def test_detect_autoscale_lag_flat_then_scale():
    rows = [cap_row(0), cap_row(1, queued_avg=5, queued_max=8), cap_row(2, queued_avg=6, queued_max=9),
            cap_row(3, queued_avg=3, queued_max=4, nodes_min=3, nodes_max=6, node_joins=3), cap_row(4, nodes_min=6, nodes_max=6)]
    eps = cplane.detect_autoscale_lag(rows)
    assert len(eps) == 1
    e = eps[0]
    assert e["lag_hours"] == 2 and e["hours"] == 3 and e["peak_queued"] == 9 and e["nodes_at_start"] == 3 and e["nodes_peak"] == 6 and e["scaled"]


def test_detect_autoscale_lag_never_scaled_and_prompt_scale_ignored():
    never = [cap_row(0, queued_avg=2, queued_max=3), cap_row(1, queued_avg=2, queued_max=3), cap_row(2)]
    e = cplane.detect_autoscale_lag(never)
    assert len(e) == 1 and e[0]["lag_hours"] is None and not e[0]["scaled"]
    prompt = [cap_row(0, queued_avg=2, queued_max=3, nodes_min=3, nodes_max=5, node_joins=2), cap_row(1)]
    assert cplane.detect_autoscale_lag(prompt) == []
    assert cplane.detect_autoscale_lag([cap_row(0, queued_avg=0.5)]) == []  # below the threshold


def test_detect_splits_on_gaps_in_hours():
    rows = [cap_row(0, queued_avg=2), cap_row(5, queued_avg=2)]
    assert len(cplane.detect_autoscale_lag(rows)) == 2


def test_cpu_churn_headroom_shapes_flag_seeded():
    rows = [cap_row(0), cap_row(1, cpu_avg=0.9, cpu_max=0.99, node_leaves=1, nodes_min=2, simulated=True)]
    cpu = cplane.shape_cpu(rows, "hour")
    assert cpu["peak_pct"] == 99.0 and cpu["hours_above_80"] == 1 and cpu["seeded"] and cpu["seeded_hours"] == 1 and cpu["live_hours"] == 1
    assert cpu["series"][1]["simulated"] is True and cpu["series"][0]["simulated"] is False
    ch = cplane.shape_churn(rows, "hour")
    assert ch["leaves"] == 1 and ch["events"][0]["leaves"] == 1
    hd = cplane.shape_headroom(rows, {hr(0): 10}, "hour")
    assert hd["peak_heap_pct"] == 40.0 and hd["min_headroom_pct"] == 60.0 and hd["series"][0]["query_peak_pct"] == 10.0


def test_day_bucketing_keeps_simulated_flag_and_means():
    rows = [cap_row(0, cpu_avg=0.2), cap_row(1, cpu_avg=0.4, simulated=True)]
    day = cplane.shape_cpu(rows, "day")["series"]
    assert len(day) == 1 and abs(day[0]["cpu_avg"] - 0.3) < 1e-9 and day[0]["simulated"] is True


def test_resource_group_saturation_against_limits():
    rows = [{"hour": hr(0), "rg": "adhoc", "samples": 60, "running_sum": 300, "running_max": 10, "queued_sum": 60, "queued_max": 5, "simulated": False},
            {"hour": hr(1), "rg": "adhoc", "samples": 60, "running_sum": 120, "running_max": 4, "queued_sum": 0, "queued_max": 0, "simulated": False},
            {"hour": hr(0), "rg": "global", "samples": 60, "running_sum": 60, "running_max": 2, "queued_sum": 0, "queued_max": 0, "simulated": False}]
    r = cplane.shape_rg(rows, {"adhoc": (10, 100)}, "hour")
    g = {x["rg"]: x for x in r["groups"]}
    assert g["adhoc"]["peak_saturation"] == 1.0 and g["adhoc"]["saturated_hours"] == 1 and g["adhoc"]["queued_hours"] == 1 and g["adhoc"]["queue_fill"] == 0.05
    assert g["global"]["hard_concurrency_limit"] is None and r["series_keys"] == ["adhoc"] and r["series"][0]["adhoc"] == 100.0
    assert r["groups"][0]["rg"] == "adhoc"


def test_concurrency_heatmap_weekday_by_hour():
    sat = datetime(2026, 12, 12, 14, tzinfo=UTC)  # a Saturday, weekday() == 5
    r = cplane.shape_heatmap([{"hour": sat, "running_avg": 4.0, "simulated": False}, {"hour": sat + timedelta(days=7), "running_avg": 8.0, "simulated": False}])
    assert r["matrix"][5][14] == 6.0 and r["peak"] == {"running": 6.0, "weekday": 5, "hour": 14} and len(r["matrix"]) == 7 and len(r["matrix"][0]) == 24


async def test_capacity_plane_reports_every_metric_and_history_split():
    db = FakeDb().when("FROM platform_metrics_capacity", [cap_row(0), cap_row(1, simulated=True)])
    out = await cplane.capacity_plane(make_ctx(db=db), 7)
    assert set(out["metrics"]) == set(catalog.for_tab("capacity")) and out["history"] == {"hours": 2, "seeded_hours": 1, "live_hours": 1}
    assert all("definition" in m and "source" in m and "error" not in m for m in out["metrics"].values())


# ------------------------------------------------------------------------------------------ governance
def test_denied_shape_combines_queries_and_api():
    q = [{"t": datetime(2026, 12, 1), "queries": 200, "denied": 4}]
    api = [{"t": datetime(2026, 12, 1), "status": 403, "n": 7}, {"t": datetime(2026, 12, 1), "status": 401, "n": 2}]
    r = gplane.shape_denied(q, api, [{"user_name": "bo", "denied": 4}], [{"tbl": "iceberg.s.t", "n": 3}], "day")
    assert r["totals"] == {"queries": 200, "denied_queries": 4, "rate": 0.02, "api_403": 7, "api_401": 2, "api_422": 0, "api_denied": 9,
                           "denied_total": 13, "denied_users": 1, "combined_rate": round(13 / 209, 6)} and r["top_tables"][0]["table"] == "iceberg.s.t"


def test_denied_shape_counts_write_guard_and_merges_users_and_endpoints():
    api = [{"t": datetime(2026, 12, 1), "status": 422, "n": 2}]
    r = gplane.shape_denied([], api, [{"user_name": "bo", "denied": 1}], [], "day", [{"user_name": "bo", "n": 2}, {"user_name": "cy", "n": 1}],
                            [{"endpoint": "POST /api/v1/jobs", "n": 2}])
    assert r["totals"]["api_422"] == 2 and r["totals"]["denied_users"] == 2 and r["series"][0]["api_denied"] == 2
    assert r["top_users"][0] == {"user": "bo", "denied_queries": 1, "api_denied": 2, "denied": 3} and r["top_endpoints"] == [{"endpoint": "POST /api/v1/jobs", "denied": 2}]


def test_churn_shape_counts_kinds_and_flags_seeded():
    counts = [{"t": datetime(2026, 12, 1), "kind": "grant", "n": 2, "simulated": True}, {"t": datetime(2026, 12, 1), "kind": "member", "n": 1, "simulated": False}]
    r = gplane.shape_churn(counts, [{"ts": T0, "kind": "grant", "action": "add", "subject": "s", "detail": {}, "simulated": True}], {"grants": 3}, "day")
    assert r["series"][0]["grant"] == 2 and r["total_changes"] == 3 and r["seeded"] is True and r["recent"][0]["simulated"] is True


def test_worksheet_shape_joins_saved_and_runs_by_team():
    r = gplane.shape_worksheets([{"owner": "ana", "saved": 3, "shared": 1}], [{"user_name": "ana", "runs": 10}, {"user_name": "bo", "runs": 5}],
                                {"ana": "analytics", "bo": "analytics"}, [{"t": datetime(2026, 12, 1), "runs": 15}], "day")
    assert r["by_team"][0] == {"team": "analytics", "users": 2, "saved": 3, "shared": 1, "editor_runs": 15} and r["totals"]["editor_runs"] == 15


def test_job_reliability_shape():
    rows = [{"t": datetime(2026, 12, 1), "runs": 10, "ok": 8, "retries": 3}]
    r = gplane.shape_jobs(rows, [{"t": datetime(2026, 12, 1), "runs": 4, "ok": 4, "retries": 0}], {"failures": 2, "recovered": 1, "mttr_s": 120.04},
                          [{"name": "j", "team": "t", "runs": 5, "failed": 2}], "day")
    assert r["jobs"]["totals"] == {"runs": 10, "succeeded": 8, "success_rate": 0.8, "retries": 3} and r["dags"]["totals"]["success_rate"] == 1.0
    assert r["recovery"]["mttr_s"] == 120.0 and r["least_reliable"][0]["failure_rate"] == 0.4


def test_platform_jobs_shape():
    internal = [{"t": datetime(2026, 12, 1), "source": "gov_inventory", "queries": 40, "failed": 1, "wall_s": 12.0},
                {"t": datetime(2026, 12, 1), "source": "cluster_overview", "queries": 100, "failed": 0, "wall_s": 3.0}]
    r = gplane.shape_platform_jobs(internal, [{"action": "optimize", "runs": 3, "last": T0}], {"objects": 10, "last_seen_at": T0, "tables": 4, "columns": 5}, {"days": 30, "events": 7}, "day")
    assert r["internal_total"] == 140 and r["by_source"][0]["source"] == "cluster_overview" and r["iceberg_maintenance"][0]["runs"] == 3 and r["retention"]["days"] == 30


async def test_governance_tab_serves_every_metric_even_with_no_data():
    out = await gplane.governance(make_ctx(), 30)
    assert set(out["metrics"]) == set(catalog.for_tab("governance")) and all("error" not in m for m in out["metrics"].values()), out["metrics"]


# ------------------------------------------------------------------------------------------ cross plane
def test_cost_hours_pivots_top_groups_and_other():
    rows = [{"hour": hr(0), "resource_group": g, "cost_usd": c} for g, c in [("prod", 5.0), ("adhoc", 1.0)]] + [{"hour": hr(1), "resource_group": "prod", "cost_usd": 2.0}]
    r = xplane.shape_cost_hours(rows)
    assert r["groups"] == ["prod", "adhoc"] and r["series"][0] == {"t": label(hr(0), "hour"), "other": 0.0, "prod": 5.0, "adhoc": 1.0} and r["total_usd"] == 8.0
    many = [{"hour": hr(0), "resource_group": f"g{i}", "cost_usd": 10 - i} for i in range(8)]
    r = xplane.shape_cost_hours(many)
    assert len(r["groups"]) == xplane.TOP_GROUPS + 1 and r["groups"][-1] == "other" and r["series"][0]["other"] == 4 + 3


def test_retries_shape_summary():
    d = hr(0)
    rows = [{"query_id": "a", "ts": d, "user_name": "u", "error_code": "PERMISSION_DENIED", "tables": ["t"], "fingerprint": "f", "n": 2, "first_at": d + timedelta(seconds=90), "ok": True, "ok_at": d + timedelta(seconds=300)},
            {"query_id": "b", "ts": d, "user_name": "u", "error_code": "PERMISSION_DENIED", "tables": ["t"], "fingerprint": "g", "n": 1, "first_at": d + timedelta(seconds=30), "ok": False, "ok_at": None},
            {"query_id": "c", "ts": d, "user_name": "u", "error_code": "PERMISSION_DENIED", "tables": [], "fingerprint": "h", "n": None, "first_at": None, "ok": None, "ok_at": None}]
    r = xplane.shape_retries(rows, 30)
    assert (r["denied"], r["retried"], r["retried_ok"]) == (3, 2, 1) and r["retry_rate"] == round(2 / 3, 6) and r["rows"][0]["success_after_s"] == 300.0
    assert r["rows"][2]["retried"] is False and r["rows"][2]["succeeded"] is None


async def test_retry_sql_is_parameterised_by_window_minutes():
    db = FakeDb()
    await xplane.denied_retries(make_ctx(db=db), T0, "day", retry_minutes=15)
    sql, args = db.executed[-1]
    assert "make_interval(mins => %s)" in sql and args[0] == 15 and len(args) == 2 and "q.tables && d.tables" in sql and "q.fingerprint = d.fingerprint" in sql


def test_retries_shape_mixes_api_and_query_denials_and_counts_users():
    d = hr(0)
    rows = [{"query_id": "api-1", "ts": d, "user_name": "ann", "status": 422, "method": "POST", "path": "/api/v1/jobs", "n": 1,
             "first_at": d + timedelta(seconds=60), "ok": True, "ok_at": d + timedelta(seconds=60)},
            {"query_id": "api-2", "ts": d, "user_name": "bob", "status": 403, "method": "POST", "path": "/api/v1/platform_metrics/refresh", "n": None,
             "first_at": None, "ok": None, "ok_at": None},
            {"query_id": "q", "ts": d, "user_name": "ann", "tables": ["t"], "fingerprint": "f", "n": None, "first_at": None, "ok": None, "ok_at": None}]
    r = xplane.shape_retries(rows, 30)
    assert (r["denied"], r["api_denied"], r["users_denied"], r["users_retried"], r["users_retried_ok"]) == (3, 2, 2, 1, 1)
    assert r["rows"][0]["kind"] == "api" and r["rows"][0]["tables"] == ["POST /api/v1/jobs (422)"] and r["rows"][2]["kind"] == "query"


def test_overlay_marks_seeded_hours_and_joins_load():
    hourly = [{"hour": hr(0), "queries": 10, "failed": 1}, {"hour": hr(1), "queries": 5, "failed": 0}]
    hists = [{"hour": hr(0), "bucket": hist.bucket_of(30), "n": 10}]
    cap = [{"hour": hr(0), "cpu_avg": 0.5, "running_avg": 4.0, "queued_avg": 1.0, "nodes_max": 3, "simulated": True}]
    r = xplane.shape_overlay(hourly, hists, cap)
    assert r["seeded"] and r["seeded_hours"] == 1 and r["series"][0]["cpu_pct"] == 50.0 and 10 < r["series"][0]["queue_p95_s"] <= 30
    assert r["series"][1]["cpu_pct"] is None and r["hours_with_cluster_load"] == 1


async def test_cross_plane_tab_serves_every_metric_even_with_no_data():
    out = await xplane.cross_plane(make_ctx(), 7, 30)
    assert set(out["metrics"]) == set(catalog.for_tab("cross")) and all("error" not in m for m in out["metrics"].values()), out["metrics"]


# ------------------------------------------------------------------------------------------ capacity rollups + backfill
def test_rg_counts():
    assert capacity.rg_counts([["adhoc", "RUNNING", 3], ["adhoc", "QUEUED", 2], ["adhoc", "DISPATCHING", 1], [None, "RUNNING", 1]]) == {"adhoc": (3, 3), "global": (1, 0)}


async def test_fold_samples_starts_from_stored_hour_and_stores_state():
    db = FakeDb().when("FROM platform_metrics_state", [{"value": "2026-12-10T10:00:00+00:00"}]).when("SELECT max\\(ts\\)", [{"m": T0 + timedelta(minutes=10)}])
    await capacity.fold_samples(db)
    sql, args = db.calls("INSERT INTO platform_metrics_capacity")[0]
    assert "lag(active_nodes)" in sql and args[0] == args[1] == datetime(2026, 12, 10, 10, tzinfo=UTC)
    assert db.calls("INSERT INTO platform_metrics_state")


def test_simulation_is_deterministic_flagged_and_has_detectable_episodes():
    end = datetime(2026, 12, 19, 0, tzinfo=UTC)
    hours = [end - timedelta(days=30) + timedelta(hours=i) for i in range(30 * 24)]
    demand = capacity.demand_index({}, hours)
    cap1, rg1, eps = capacity.simulate_capacity(hours, demand, dict(capacity.DEFAULT_LIMITS), seed=7, end=end)
    cap2, _, _ = capacity.simulate_capacity(hours, demand, dict(capacity.DEFAULT_LIMITS), seed=7, end=end)
    assert cap1 == cap2 and len(cap1) == 720 and len(rg1) == 720 * 4 and len(eps) == 4
    lag = cplane.detect_autoscale_lag([{**r, "simulated": True} for r in cap1])
    assert len(lag) == 2 and [e["lag_hours"] for e in lag] == [2, 3] and all(e["simulated"] for e in lag)
    churn = [r for r in cap1 if r["node_joins"] or r["node_leaves"]]
    assert sum(r["node_joins"] for r in churn) >= 6 and sum(r["node_leaves"] for r in churn) >= 5
    assert all(0 < r["cpu_avg"] <= 0.97 for r in cap1) and all(r["nodes_min"] <= r["nodes_max"] for r in cap1)
    assert {r["rg"] for r in rg1} == {"prod", "dashboards", "adhoc", "workflows"}
    assert all(r["running_max"] <= capacity.DEFAULT_LIMITS[r["rg"]][0] for r in rg1)


def test_demand_follows_query_history_when_present():
    hours = [T0 + timedelta(hours=i) for i in range(48)]
    counts = {h: (100.0 if 8 <= h.hour < 18 else 5.0) for h in hours}
    d = capacity.demand_index(counts, hours)
    busy, quiet = next(h for h in hours if h.hour == 13), next(h for h in hours if h.hour == 3)
    assert d[busy] == 1.0 and d[quiet] == 0.05


async def test_backfill_writes_only_simulated_rows_and_replaces_old_audit():
    db = FakeDb()
    out = await capacity.backfill(make_ctx(db=db), days=30, now=datetime(2026, 12, 19, 5, 30, tzinfo=UTC))
    assert out["simulated"] is True and out["hours"] == 720 and len(out["episodes"]) == 4
    cap_sql = [s for s, _ in db.executed if s.startswith("INSERT INTO platform_metrics_capacity")][0]
    assert cap_sql.rstrip().endswith("WHERE platform_metrics_capacity.simulated")  # never overwrites a live hour
    rows = [a for s, a in db.executed if s.startswith("INSERT INTO platform_metrics_capacity")]
    assert all(a[-1] is True for a in rows) and rows[0][0] == datetime(2026, 11, 19, 5, tzinfo=UTC)
    assert db.calls("DELETE FROM platform_metrics_audit WHERE simulated") and len(db.calls("INSERT INTO platform_metrics_audit")) == len(capacity.SIM_AUDIT)


async def test_clear_simulated_deletes_only_flagged_rows():
    db = FakeDb()
    await capacity.clear_simulated(db)
    assert len(db.calls("WHERE simulated")) == 3


# ------------------------------------------------------------------------------------------ audit
def test_audit_diff_add_change_remove():
    old = {"a|b|*": {"team": "a", "catalog": "b", "schema": "*", "allow_write": True}, "x|y|z": {"team": "x", "catalog": "y", "schema": "z", "allow_write": True}}
    new = {"a|b|*": ({"team": "a", "catalog": "b", "schema": "*", "allow_write": False}, "a -> b.*"), "n|c|s": ({"team": "n"}, "n -> c.s")}
    got = {(a, s) for a, s, _ in audit.diff("grant", old, new)}
    assert got == {("change", "a -> b.*"), ("add", "n -> c.s"), ("remove", "x -> y.z")}


def test_audit_entry_subjects():
    assert audit.entry("member", {"team": "t", "user_name": "u", "role": "editor"})[2] == "u"
    assert audit.entry("mapping", {"id": 1, "team": "t", "match_type": "group", "pattern": "g", "priority": 5})[2] == "group:g"


async def test_snapshot_first_run_is_a_silent_baseline_then_records_changes():
    db = FakeDb().when("FROM workflow_rbac_grants", [{"team": "a", "catalog": "c", "schema_name": "s", "allow_write": True}])
    await audit.snapshot_once(db)
    assert not db.calls("INSERT INTO platform_metrics_audit") and db.calls("INSERT INTO platform_metrics_snapshot")
    db2 = FakeDb().when("FROM workflow_rbac_grants", [{"team": "a", "catalog": "c", "schema_name": "s", "allow_write": True}])
    db2.when("FROM platform_metrics_state", [{"value": "1"}])
    await audit.snapshot_once(db2)
    adds = db2.calls("INSERT INTO platform_metrics_audit")
    assert len(adds) == 1 and adds[0][1][:3] == ("grant", "add", "a -> c.s")


# ------------------------------------------------------------------------------------------ api log
def test_apilog_aggregate_counts_hours_per_status_and_user():
    rows = [{"id": 1, "ts": T0 + timedelta(minutes=1), "user_name": "Bob", "status": 403},
            {"id": 2, "ts": T0 + timedelta(minutes=3), "user_name": "bob", "status": 403},
            {"id": 3, "ts": T0, "user_name": "bob", "status": 422},
            {"id": 4, "ts": T0, "user_name": "pm_dee_1", "status": 403}]  # test users count live; cleanup removes them
    assert apilog.aggregate(rows) == {(T0, 403, "bob"): 2, (T0, 422, "bob"): 1, (T0, 403, "pm_dee_1"): 1}


async def test_apilog_flush_stores_batch_and_advances_the_watermark():
    rows = [{"id": 7, "ts": T0, "user_name": "amy", "status": 401}, {"id": 9, "ts": T0, "user_name": "test_u", "status": 403}]
    db = FakeDb().when("FROM core_access_events", rows)
    assert await apilog.flush(db) == 2
    assert db.calls("INSERT INTO platform_metrics_api") and db.calls("INSERT INTO platform_metrics_state")
    assert db.calls("INSERT INTO platform_metrics_state")[0][1][-1] == "9"


async def test_apilog_flush_without_the_core_table_is_a_no_op():
    db = FakeDb().when("FROM core_access_events", error=RuntimeError("undefined table"))
    assert await apilog.flush(db) == 0


async def test_recompute_clears_resets_and_rereads(monkeypatch):
    from console_api.features.platform_metrics import recompute

    seen: list[str] = []

    def stub(name: str):
        async def fn(*a, **k):
            seen.append(name)
            return 0
        return fn
    monkeypatch.setattr(recompute.worker, "consume", stub("consume"))
    monkeypatch.setattr(recompute.worker, "consume_internal", stub("internal"))
    monkeypatch.setattr(recompute.capacity, "refresh_cost", stub("cost"))
    db = FakeDb().when(r"min\(COALESCE", [{"min": T0 + timedelta(minutes=20)}])
    out = await recompute.recompute(make_ctx(db=db))
    assert seen == ["consume", "internal", "cost"] and out["since"].startswith("2026-12-10T12:00")
    assert db.calls("DELETE FROM platform_metrics_hourly WHERE hour >= %s") and db.calls("DELETE FROM platform_metrics_api")
    assert db.calls("DELETE FROM platform_metrics_hourly WHERE user_name ~*")
    assert len(db.calls("INSERT INTO core_watermarks")) == 2


# ------------------------------------------------------------------------------------------ catalog + wiring
def test_every_metric_has_tab_definition_source_and_a_function():
    assert {t["id"] for t in catalog.TABS} == {m["tab"] for m in catalog.METRICS.values()}
    funcs = {**qplane.METRIC_FUNCS, **gplane.METRIC_FUNCS, **xplane.METRIC_FUNCS}
    capacity_ids = set(catalog.for_tab("capacity"))
    assert set(funcs) | capacity_ids == set(catalog.METRICS) and not set(funcs) & capacity_ids
    for mid, m in catalog.METRICS.items():
        assert m["title"] and m["definition"].endswith(".") and m["source"], mid
        assert len(m["definition"].split(". ")) == 1, f"{mid}: definition must be one sentence"
    assert len(catalog.METRICS) == 11 + 6 + 5 + 3


async def test_tick_runs_every_stage(monkeypatch):
    calls: list[str] = []

    def stub(name: str):
        async def fn(*a, **k):
            calls.append(name)
            return 0
        return fn
    monkeypatch.setattr(worker, "consume", stub("consume"))
    monkeypatch.setattr(worker, "consume_internal", stub("internal"))
    monkeypatch.setattr(worker.capacity, "fold_samples", stub("fold"))
    monkeypatch.setattr(worker.capacity, "sample_resource_groups", stub("rg"))
    monkeypatch.setattr(worker.capacity, "refresh_cost", stub("cost"))
    monkeypatch.setattr(worker.audit, "snapshot_once", stub("audit"))
    monkeypatch.setattr(worker.apilog, "flush", stub("api"))
    worker._last.update(cost=0.0, prune=0.0)
    await worker.tick(make_ctx())
    assert calls == ["consume", "internal", "fold", "rg", "audit", "api", "cost"]


async def test_consume_stores_batches_and_stops_on_short_batch():
    row = {"query_id": "q", "user_name": "ana", "source": "x", "state": "FINISHED", "end_time": T0, "completed_seq": 3}
    db = FakeDb().when("FROM core_watermarks", [{"value": 0}])
    db.when("FROM query_events_completed", [row])
    n = await worker.consume(make_ctx(db=db))
    assert n == 1 and db.calls("INSERT INTO platform_metrics_hourly") and db.calls("INSERT INTO core_watermarks")


# ------------------------------------------------------------------------------------------ http
async def test_http_catalog_status_and_admin_gates():
    db = FakeDb().when(r"AS hours, count\(\*\) FILTER \(WHERE simulated\)", [{"hours": 720, "seeded": 700, "first": T0, "last": hr(5)}])
    async with app_client(["platform_metrics"], db=db, user="bob", admins="admin") as c:
        cat = (await c.get("/api/v1/platform_metrics/catalog")).json()
        assert len(cat["metrics"]) == len(catalog.METRICS) and {t["id"] for t in cat["tabs"]} == {"query", "capacity", "governance", "cross"}
        st = (await c.get("/api/v1/platform_metrics/status")).json()
        assert st["capacity"]["seeded_hours"] == 700 and st["capacity"]["live_hours"] == 20
        assert (await c.post("/api/v1/platform_metrics/refresh")).status_code == 403
        assert (await c.post("/api/v1/platform_metrics/capacity/backfill", json={"days": 30})).status_code == 403
        assert (await c.delete("/api/v1/platform_metrics/capacity/backfill")).status_code == 403
        assert (await c.get("/api/v1/platform_metrics/query-plane", params={"dim": "bogus"})).status_code == 422
        assert (await c.get("/api/v1/platform_metrics/query-plane", params={"days": 0})).status_code == 422
        for p in ("query-plane", "capacity", "governance", "cross-plane"):
            r = await c.get(f"/api/v1/platform_metrics/{p}")
            assert r.status_code == 200 and r.json()["metrics"], p


async def test_http_admin_backfill_and_clear():
    db = FakeDb()
    async with app_client(["platform_metrics"], db=db, user="admin", admins="admin") as c:
        r = await c.post("/api/v1/platform_metrics/capacity/backfill", json={"days": 2, "seed": 3})
        assert r.status_code == 200 and r.json()["hours"] == 48 and r.json()["simulated"] is True
        assert (await c.delete("/api/v1/platform_metrics/capacity/backfill")).status_code == 200


def test_top_users_rank_a_denied_query_above_an_api_refusal_at_a_tie():
    api_users = [{"user_name": f"u{i:02d}", "n": 1} for i in range(12)]
    d = gplane.shape_denied([], [], [{"user_name": "zed", "denied": 1}], [], "hour", api_users, [])
    assert d["top_users"][0]["user"] == "zed" and len(d["top_users"]) == 10
