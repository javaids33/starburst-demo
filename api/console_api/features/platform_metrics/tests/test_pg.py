# ruff: noqa: E501
"""Real-Postgres checks of every metric's SQL (needs CONSOLE_TEST_DATABASE_URL; each test gets a throwaway schema)."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from console_api.features.platform_metrics import (
    apilog,
    audit,
    capacity,
    catalog,
    cplane,
    gplane,
    qplane,
    recompute,
    rollup,
    testdata,
    worker,
    xplane,
)
from console_api.testing import make_ctx

pytestmark = [
    pytest.mark.skipif(not os.environ.get("CONSOLE_TEST_DATABASE_URL"), reason="CONSOLE_TEST_DATABASE_URL not set"),
    pytest.mark.pg_features("platform_metrics", "teams", "workflow_rbac", "lineage", "jobs", "dags", "query_editor", "cluster_overview",
                            "cost_model", "resource_groups", "iceberg_maintenance", "gov_tags", "gov_inventory"),
]

NOW = datetime.now(UTC).replace(minute=30, second=0, microsecond=0)


def ago(**kw: float) -> datetime:
    return NOW - timedelta(**kw)


_seq = [0]


async def add_event(db: Any, **kw: Any) -> dict[str, Any]:
    _seq[0] += 1
    row = {"query_id": f"q{_seq[0]}", "user_name": "ana", "source": "tableau", "user_agent": "Trino JDBC Driver/468", "state": "FINISHED", "internal": False,
           "end_time": ago(hours=2), "create_time": ago(hours=2), "resource_group": "adhoc", "queued_s": 0.2, "planning_s": 0.1, "execution_s": 1.0, "cpu_s": 2.0, "wall_s": 1.3,
           "physical_input_bytes": 5000, "physical_input_rows": 100, "output_rows": 10, "peak_total_memory_bytes": 1024, "groups": ["analysts"],
           "tables": ["iceberg.s.t"], "fingerprint": "fp-a", "sql": "SELECT 1", "completed_seq": _seq[0]} | kw
    cols = list(row)
    await db.execute(f"INSERT INTO query_events ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})", *row.values())
    return row


async def roll(db: Any) -> None:
    rows = await db.fetch("SELECT * FROM query_events WHERE NOT internal")
    await rollup.store(db, rollup.aggregate(rows))


async def test_query_plane_sql_runs_and_numbers_add_up(pg_db):
    for i in range(6):
        await add_event(pg_db, user_name="ana", end_time=ago(hours=2, minutes=i))
    await add_event(pg_db, user_name="bo", source="superset", user_agent="Trino Python Client/0.341.0", state="FAILED", error_code="TABLE_NOT_FOUND", error_type="USER_ERROR", end_time=ago(hours=3))
    await add_event(pg_db, user_name="bo", state="FAILED", error_code="PERMISSION_DENIED", error_type="USER_ERROR", failure_message="Access Denied: x", end_time=ago(hours=3), fingerprint="fp-d")
    await add_event(pg_db, user_name="cy", source="console-editor", output_table="iceberg.s.out", written_bytes=900, written_rows=9, tables=[], fingerprint=None, end_time=ago(hours=4))
    await add_event(pg_db, user_name="cy", peak_total_memory_bytes=600 * 1024 * 1024, spilled_bytes=5000, end_time=ago(hours=4))
    await roll(pg_db)
    await pg_db.execute("INSERT INTO lineage_edges (src, dst, edge_type) VALUES ('iceberg.s.base', 'iceberg.s.t', 'view')")
    ctx = make_ctx(db=pg_db)
    out = await qplane.query_plane(ctx, 2)
    m = out["metrics"]
    assert set(m) == set(catalog.for_tab("query"))
    assert {k: v["error"] for k, v in m.items() if "error" in v} == {}
    f = m["failure_rate"]["totals"]
    assert f["queries"] == 10 and f["failed"] == 2 and f["denied"] == 1 and [e["error_code"] for e in m["failure_rate"]["top_errors"]][0] in ("TABLE_NOT_FOUND", "PERMISSION_DENIED")
    assert m["queue_wait"]["overall"]["n"] == 10 and m["queue_wait"]["overall"]["p50"] is not None
    assert m["plan_vs_exec"]["overall"]["execution_s"] > 0
    assert m["cost_by_dim"]["rows"][0]["key"] == "ana" and m["cost_by_dim"]["rows"][0]["queries"] == 6
    assert (await qplane.cost_by_dim(ctx, qplane.since_of(2), "day", dim="group"))["rows"][0]["key"] == "analysts"
    assert m["write_footprint"]["by_table"][0]["fqn"] == "iceberg.s.out" and m["write_footprint"]["by_table"][0]["written_bytes"] == 900
    assert m["view_usage"]["available"] and m["view_usage"]["views"][0]["view"] == "iceberg.s.t" and m["view_usage"]["views"][0]["reads"] == 9
    assert m["view_usage"]["base_tables"][0]["table"] == "iceberg.s.base"
    rep = m["repeated_queries"]["rows"][0]
    assert rep["fingerprint"] == "fp-a" and rep["runs"] >= 7 and "ana" in rep["users"]
    tools = {t["tool"]: t for t in m["client_adoption"]["tools"]}
    assert tools["tableau"]["users"] >= 1 and tools["trino-console"]["queries"] == 1 and any(d["driver"] == "trino-python-client" for d in m["client_adoption"]["drivers"])
    assert m["memory_pressure"]["spill_events"] == 1 and m["memory_pressure"]["top"][0]["spilled_bytes"] == 5000
    assert m["table_heat"]["available"] is False


async def test_replayed_batch_is_not_double_counted_when_store_fails_midway(pg_db):
    await add_event(pg_db)
    agg = rollup.aggregate(await pg_db.fetch("SELECT * FROM query_events"))
    agg.denials.append({"query_id": None, "ts": NOW, "user_name": "x", "error_code": "E", "fingerprint": None, "tables": [], "message": ""})  # NOT NULL violation
    with pytest.raises(Exception):  # noqa: B017
        await rollup.store(pg_db, agg)
    assert await pg_db.fetchval("SELECT count(*) FROM platform_metrics_hourly") == 0


async def test_capacity_fold_churn_resource_groups_and_headroom(pg_db):
    t = ago(hours=1).replace(minute=0)
    for i, nodes in enumerate([3, 3, 3, 4, 2, 2]):
        await pg_db.execute("INSERT INTO cluster_overview_samples (ts, active_nodes, running, queued, blocked, heap_used_bytes, heap_max_bytes, cpu_load, up) "
                            "VALUES (%s, %s, %s, %s, 0, %s, %s, %s, true)", t + timedelta(minutes=i), nodes, 4, 2 if i > 2 else 0, 600, 1000, 0.5)
    assert await capacity.fold_samples(pg_db) >= 1
    row = await pg_db.fetchrow("SELECT * FROM platform_metrics_capacity WHERE hour = %s", t)
    assert row["samples"] == 6 and row["nodes_min"] == 2 and row["nodes_max"] == 4 and row["node_joins"] == 1 and row["node_leaves"] == 2 and not row["simulated"]
    assert row["queued_max"] == 2 and abs(row["cpu_avg"] - 0.5) < 1e-9
    await pg_db.execute("INSERT INTO trino_rg.resource_groups (name, max_queued, hard_concurrency_limit) SELECT 'adhoc2', 50, 4 WHERE NOT EXISTS (SELECT 1 FROM trino_rg.resource_groups WHERE name = 'adhoc2')")
    for run, que in ((2, 0), (4, 3)):
        await pg_db.execute("INSERT INTO platform_metrics_rg (hour, rg, samples, running_sum, running_max, queued_sum, queued_max) VALUES (%s, 'adhoc2', 1, %s, %s, %s, %s) "
                            "ON CONFLICT (hour, rg) DO UPDATE SET running_max = GREATEST(platform_metrics_rg.running_max, EXCLUDED.running_max), queued_max = EXCLUDED.queued_max, "
                            "running_sum = platform_metrics_rg.running_sum + EXCLUDED.running_sum, samples = platform_metrics_rg.samples + 1", t, run, run, que, que)
    out = await cplane.capacity_plane(make_ctx(db=pg_db), 2)
    m = out["metrics"]
    assert {k: v["error"] for k, v in m.items() if "error" in v} == {}
    assert m["node_churn"]["joins"] == 1 and m["node_churn"]["leaves"] == 2 and m["cpu_utilisation"]["peak_pct"] is not None and not m["cpu_utilisation"]["seeded"]
    assert m["heap_headroom"]["peak_heap_pct"] == 60.0
    g = {x["rg"]: x for x in m["rg_saturation"]["groups"]}
    assert g["adhoc2"]["peak_saturation"] == 1.0 and g["adhoc2"]["queued_hours"] == 1
    assert len(m["concurrency_heatmap"]["matrix"]) == 7


async def test_backfill_is_marked_simulated_never_overwrites_live_and_shows_episodes(pg_db):
    live_hour = ago(hours=1).replace(minute=0)
    await pg_db.execute("INSERT INTO platform_metrics_capacity (hour, samples, nodes_min, nodes_max, cpu_avg, simulated) VALUES (%s, 240, 1, 1, 0.11, false)", live_hour)
    ctx = make_ctx(db=pg_db)
    res = await capacity.backfill(ctx, days=30, now=NOW)
    assert res["simulated"] and res["hours"] == 720 and len(res["episodes"]) == 4
    live = await pg_db.fetchrow("SELECT * FROM platform_metrics_capacity WHERE hour = %s", live_hour)
    assert live["simulated"] is False and live["cpu_avg"] == 0.11
    assert await pg_db.fetchval("SELECT count(*) FROM platform_metrics_capacity WHERE simulated") >= 719
    await capacity.backfill(ctx, days=30, now=NOW)  # re-run replaces simulated rows, no duplicates
    assert await pg_db.fetchval("SELECT count(*) FROM platform_metrics_capacity") == 720
    await capacity.backfill(ctx, days=30, now=NOW + timedelta(hours=5))  # a later run: no simulated hours left behind it
    assert await pg_db.fetchval("SELECT count(*) FROM platform_metrics_capacity WHERE simulated AND hour < %s",
                                (NOW + timedelta(hours=5) - timedelta(days=30)).replace(minute=0, second=0, microsecond=0)) == 0
    assert await pg_db.fetchval("SELECT count(*) FROM platform_metrics_capacity WHERE NOT simulated") == 1
    out = (await cplane.capacity_plane(ctx, 30))["metrics"]
    assert out["autoscale_lag"]["seeded"] and out["autoscale_lag"]["episode_count"] >= 2 and all(e["simulated"] for e in out["autoscale_lag"]["episodes"])
    assert out["node_churn"]["joins"] >= 6 and out["node_churn"]["seeded_hours"] >= 719
    assert out["rg_saturation"]["groups"][0]["peak_saturation"] is not None
    assert (await gplane.governance(ctx, 30))["metrics"]["grant_churn"]["seeded"] is True
    assert (await capacity.clear_simulated(pg_db))["platform_metrics_capacity"] == 719
    assert await pg_db.fetchval("SELECT count(*) FROM platform_metrics_capacity") == 1


async def test_governance_metrics_denials_audit_jobs_worksheets(pg_db):
    await add_event(pg_db, user_name="dee", state="FAILED", error_code="PERMISSION_DENIED", error_type="USER_ERROR", failure_message="Access Denied: Cannot select from iceberg.s.t", end_time=ago(hours=5))
    await add_event(pg_db, user_name="ed", source="console-editor", end_time=ago(hours=5))
    await roll(pg_db)
    await pg_db.execute("INSERT INTO platform_metrics_api (hour, status, user_name, n) VALUES (%s, 403, 'dee', 3)", ago(hours=5).replace(minute=0))
    await pg_db.execute("INSERT INTO query_editor_saved (owner, title, sql, shared) VALUES ('ed', 't', 'select 1', true), ('ed', 'u', 'select 2', false)")
    # audit: baseline then a grant, member and mapping change
    await pg_db.execute("INSERT INTO workflow_rbac_grants (team, catalog, schema_name) VALUES ('analytics', 'iceberg', 'raw')")
    assert await audit.snapshot_once(pg_db) == {"grant": 0, "member": 0, "mapping": 0}
    await pg_db.execute("INSERT INTO workflow_rbac_grants (team, catalog, schema_name, allow_write) VALUES ('analytics', 'iceberg', 'mart', false)")
    await pg_db.execute("INSERT INTO teams_teams (name) VALUES ('analytics')")
    tid = await pg_db.fetchval("SELECT id FROM teams_teams WHERE name = 'analytics'")
    await pg_db.execute("INSERT INTO teams_members (team_id, user_name, role) VALUES (%s, 'ed', 'editor')", tid)
    assert await audit.snapshot_once(pg_db) == {"grant": 1, "member": 1, "mapping": 0}
    assert await audit.snapshot_once(pg_db) == {"grant": 0, "member": 0, "mapping": 0}
    await pg_db.execute("DELETE FROM workflow_rbac_grants WHERE schema_name = 'raw'")
    assert (await audit.snapshot_once(pg_db))["grant"] == 1
    # jobs: a failure followed 60 s later by a success, plus a retry
    jid = uuid.uuid4()
    await pg_db.execute("INSERT INTO jobs_jobs (id, name, team) VALUES (%s, 'nightly', 'analytics')", jid)
    t = ago(hours=3)
    for state, attempt, off in (("failed", 1, 0), ("succeeded", 2, 60), ("succeeded", 1, 4000)):
        await pg_db.execute("INSERT INTO jobs_runs (id, job_id, version, state, attempt, started_at, finished_at) VALUES (%s, %s, 1, %s, %s, %s, %s)",
                            uuid.uuid4(), jid, state, attempt, t, t + timedelta(seconds=off))
    await pg_db.execute("INSERT INTO platform_metrics_internal (hour, source, queries, failed, wall_s) VALUES (%s, 'gov_inventory', 12, 1, 3.5)", ago(hours=4).replace(minute=0))
    await pg_db.execute("INSERT INTO gov_inventory_objects (fqn, level, catalog) VALUES ('iceberg', 'catalog', 'iceberg')")
    ctx = make_ctx(db=pg_db)
    m = (await gplane.governance(ctx, 2))["metrics"]
    assert {k: v["error"] for k, v in m.items() if "error" in v} == {}
    assert m["access_denied"]["totals"]["denied_queries"] == 1 and m["access_denied"]["totals"]["api_403"] == 3
    assert m["access_denied"]["top_tables"] == [{"table": "iceberg.s.t", "denied": 1}] or m["access_denied"]["top_tables"][0]["denied"] == 1
    gc = m["grant_churn"]
    assert gc["total_changes"] == 3 and gc["current"]["grants"] == 1 and not gc["seeded"] and {r["action"] for r in gc["recent"]} == {"add", "remove"}
    assert m["worksheet_usage"]["totals"] == {"saved": 2, "shared": 1, "editor_runs": 1}
    jr = m["job_reliability"]
    assert jr["jobs"]["totals"]["runs"] == 3 and jr["jobs"]["totals"]["retries"] == 1 and jr["recovery"]["recovered"] == 1 and jr["recovery"]["mttr_s"] == 60.0
    assert jr["least_reliable"][0]["job"] == "nightly"
    pj = m["platform_jobs"]
    assert pj["by_source"][0]["source"] == "gov_inventory" and pj["inventory"]["objects"] == 1 and pj["retention"]["events"] == 2


async def test_cross_plane_denied_then_retried_and_cost_hours(pg_db):
    t0 = ago(hours=3)
    denied = await add_event(pg_db, user_name="dee", state="FAILED", error_code="PERMISSION_DENIED", error_type="USER_ERROR", failure_message="Access Denied", end_time=t0, fingerprint="fp-x", tables=["iceberg.s.secret"])
    await add_event(pg_db, user_name="dee", end_time=t0 + timedelta(minutes=5), fingerprint="fp-other", tables=["iceberg.s.secret"], state="FAILED", error_code="PERMISSION_DENIED", failure_message="Access Denied")
    await add_event(pg_db, user_name="dee", end_time=t0 + timedelta(minutes=12), fingerprint="fp-x2", tables=["iceberg.s.secret"])  # same table, succeeded
    await add_event(pg_db, user_name="dee", end_time=t0 + timedelta(minutes=90), fingerprint="fp-x", tables=["iceberg.s.secret"])  # too late for a 30 min window
    await add_event(pg_db, user_name="other", end_time=t0 + timedelta(minutes=2), fingerprint="fp-x", tables=["iceberg.s.secret"])  # another user does not count
    await add_event(pg_db, user_name="fay", state="FAILED", error_code="PERMISSION_DENIED", failure_message="Access Denied", end_time=t0, fingerprint="fp-z", tables=["iceberg.s.private"])
    await roll(pg_db)
    ctx = make_ctx(db=pg_db)
    r = (await xplane.cross_plane(ctx, 2, 30))["metrics"]["denied_retries"]
    assert r["denied"] == 3 and r["retried"] == 2 and r["retried_ok"] == 2
    first = next(x for x in r["rows"] if x["query_id"] == denied["query_id"])
    assert first["retried"] and first["retries"] == 2 and first["succeeded"] is True and first["retry_after_s"] == 300.0 and first["success_after_s"] == 720.0
    assert next(x for x in r["rows"] if x["user"] == "fay")["retried"] is False
    wide = (await xplane.cross_plane(ctx, 2, 120))["metrics"]["denied_retries"]
    assert next(x for x in wide["rows"] if x["query_id"] == denied["query_id"])["retries"] == 3
    # cost per group by hour
    await pg_db.execute("INSERT INTO cost_model_query (query_id, end_time, resource_group, cost_total_usd) VALUES ('c1', %s, 'adhoc', 0.5), ('c2', %s, 'adhoc', 0.25), ('c3', %s, 'prod', 2)",
                        t0, t0 + timedelta(minutes=1), t0)
    await capacity.refresh_cost(pg_db, full=True)
    c = (await xplane.cross_plane(ctx, 2, 30))["metrics"]["cost_by_rg_hour"]
    assert c["total_usd"] == 2.75 and c["groups"][0] == "prod" and c["series"][0]["adhoc"] == 0.75
    assert (await xplane.cross_plane(ctx, 2, 30))["metrics"]["queue_vs_load"]["hours"] >= 1


async def test_refresh_all_end_to_end_with_watermarks(pg_db):
    for _ in range(3):
        await add_event(pg_db)
    await add_event(pg_db, internal=True, source="console-internal", client_tags=["feature:gov_inventory"])
    ctx = make_ctx(db=pg_db)
    out = await worker.refresh_all(ctx)
    assert out["events"] == 3 and out["internal_events"] == 4
    assert await pg_db.fetchval("SELECT sum(queries) FROM platform_metrics_hourly") == 3
    assert await pg_db.fetchval("SELECT sum(queries) FROM platform_metrics_internal WHERE source = 'gov_inventory'") == 1
    assert (await worker.refresh_all(ctx))["events"] == 0  # idempotent: the watermark advanced
    assert await pg_db.fetchval("SELECT sum(queries) FROM platform_metrics_hourly") == 3


async def add_access(db: Any, user: str, method: str, path: str, status: int, denied: bool, minutes_ago: float) -> None:
    await db.execute("INSERT INTO core_access_events (ts, user_name, method, path, status, denied) VALUES (%s, %s, %s, %s, %s, %s)",
                     ago(minutes=minutes_ago), user, method, path, status, denied)


async def test_api_denials_are_real_records_counted_and_retried(pg_db):
    await add_access(pg_db, "ann", "POST", "/api/v1/jobs", 422, True, 30)
    await add_access(pg_db, "ann", "POST", "/api/v1/jobs", 200, False, 20)  # retried with the right schema: succeeded
    await add_access(pg_db, "bob", "POST", "/api/v1/platform_metrics/refresh", 403, True, 25)  # never retried
    assert await apilog.flush(pg_db) == 2 and await apilog.flush(pg_db) == 0
    ctx = make_ctx(db=pg_db)
    d = (await gplane.governance(ctx, 2))["metrics"]["access_denied"]
    assert d["totals"]["api_403"] == 1 and d["totals"]["api_422"] == 1 and d["totals"]["denied_users"] == 2
    assert {e["endpoint"] for e in d["top_endpoints"]} == {"POST /api/v1/jobs", "POST /api/v1/platform_metrics/refresh"}
    r = (await xplane.cross_plane(ctx, 2, 30))["metrics"]["denied_retries"]
    assert (r["denied"], r["api_denied"], r["retried"], r["retried_ok"], r["users_denied"], r["users_retried_ok"]) == (2, 2, 1, 1, 2, 1)
    ann = next(x for x in r["rows"] if x["user"] == "ann")
    assert ann["kind"] == "api" and ann["succeeded"] is True and ann["retry_after_s"] == 600.0


async def test_recompute_drops_test_data_counted_earlier(pg_db):
    await add_event(pg_db, user_name="ana")
    await add_event(pg_db, user_name="accept_s9_a", source="accept-s9-pm")
    late = await add_event(pg_db, user_name="ben", tables=["iceberg.accept_s9_pm.orders"])  # only test objects
    await add_event(pg_db, user_name="ben", tables=["iceberg.s.t", "iceberg.scratch_x.t"])
    # the live rollup counts everything, test traffic included
    await rollup.store(pg_db, rollup.aggregate(await pg_db.fetch("SELECT * FROM query_events")))
    # then cleanup_test_data.py marks the test queries internal (its own rule: test user, test source or any test table)
    await pg_db.execute("UPDATE query_events SET internal = true WHERE user_name ~* %s OR source ~* %s "
                        "OR EXISTS (SELECT 1 FROM unnest(tables) t WHERE t ~* %s)", testdata.USER_RE, testdata.SRC_RE, testdata.SEG_RE)
    await pg_db.execute("INSERT INTO platform_metrics_hourly (hour, user_name, tool, driver, driver_version, resource_group, queries) "
                        "VALUES (%s, 'accept_s9_a', 'x', 'y', '1', 'adhoc', 5), (%s, 'pm_old', 'x', 'y', '1', 'adhoc', 5)", ago(days=60).replace(minute=0), ago(hours=9).replace(minute=0))
    await pg_db.execute("INSERT INTO platform_metrics_api (hour, status, user_name, n) VALUES (%s, 403, 'test_u', 4)", ago(hours=2).replace(minute=0))
    await add_access(pg_db, "test_u", "POST", "/x", 403, True, 10)
    await add_access(pg_db, "ann", "POST", "/x", 403, True, 10)
    await pg_db.execute("DELETE FROM core_access_events WHERE user_name ~* %s", testdata.USER_RE)  # cleanup's own delete
    out = await recompute.recompute(make_ctx(db=pg_db))
    assert out["events"] == 1 and out["api_denials"] == 1  # only the real event is replayed
    users = {r["user_name"]: int(r["q"]) for r in await pg_db.fetch("SELECT user_name, sum(queries) AS q FROM platform_metrics_hourly GROUP BY 1")}
    assert users == {"ana": 1}, users  # the test users, the old test row and the queries on test objects are gone
    assert {r["user_name"] for r in await pg_db.fetch("SELECT user_name FROM platform_metrics_api")} == {"ann"}
    assert not await pg_db.fetch("SELECT 1 FROM platform_metrics_tables WHERE fqn ~* %s", "scratch_|accept_")
    assert late["query_id"]
    again = await recompute.recompute(make_ctx(db=pg_db))
    assert again["events"] == 1  # idempotent: a second rebuild gives the same rollups, not double
    assert int(await pg_db.fetchval("SELECT sum(queries) FROM platform_metrics_hourly")) == 1


async def test_test_grants_are_audited_live_and_purged_by_recompute(pg_db):
    await pg_db.execute("INSERT INTO workflow_rbac_grants (team, catalog, schema_name) VALUES ('analytics', 'iceberg', 'raw')")
    await audit.snapshot_once(pg_db)  # baseline
    await pg_db.execute("INSERT INTO workflow_rbac_grants (team, catalog, schema_name) VALUES ('pm-audit-1', 'iceberg', 'accept_s9_pm')")
    assert (await audit.snapshot_once(pg_db))["grant"] == 1  # the live trail shows a test change (the acceptance suite needs it)
    # cleanup deletes the test grant and calls recompute: the removal is recorded, then every test change is purged
    await pg_db.execute("DELETE FROM workflow_rbac_grants WHERE team = 'pm-audit-1'")
    await recompute.recompute(make_ctx(db=pg_db))
    assert not await pg_db.fetch("SELECT 1 FROM platform_metrics_audit WHERE subject LIKE 'pm-audit-1%%'")
    assert (await audit.snapshot_once(pg_db))["grant"] == 0  # and the next tick has nothing left to record
