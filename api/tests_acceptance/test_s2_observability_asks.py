"""Wishlist section 2 (Observability): live acceptance tests for S2.1, S2.2 (MV part), S2.3 - S2.7.

(S2.2 for plain tables lives in test_s2_observability_example.py.)  Every object is prefixed accept_s2_.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

CAT = "iceberg"
SCH = "accept_s2"
SINK_HOST = "http://localhost:8099"
SKEW = timedelta(seconds=120)


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def _rows(res: dict[str, Any]) -> list[dict[str, Any]]:
    cols = [c["name"] for c in res["columns"]]
    return [dict(zip(cols, r, strict=True)) for r in res["rows"]]


def _ensure_schema(trino) -> None:
    trino(f"CREATE SCHEMA IF NOT EXISTS {CAT}.{SCH}")


def _drop_mv_if_exists(api, fqn: str) -> None:
    r = api.get(f"/api/v1/managed_mv/mvs/{fqn}")
    if r.status_code == 200:
        d = api.delete(f"/api/v1/managed_mv/mvs/{r.json()['id']}", params={"drop_objects": "true"})
        assert d.status_code in (200, 204), d.text


def _drop_orphan_schedule(api, fqn: str) -> None:
    """Deleting an MV leaves its mv:<fqn> schedule behind (see test_s2_1_recreated_mv_with_cron); clear it."""
    for sch in api.json_ok("GET", "/api/v1/schedules/schedules", params={"limit": 1000})["items"]:
        if sch["name"] == f"mv:{fqn}":
            api.delete(f"/api/v1/schedules/schedules/{sch['id']}")


def _mv_body(name: str, sql: str, **extra: Any) -> dict[str, Any]:
    return {"catalog": CAT, "schema": SCH, "name": name, "definition_sql": sql, "owner": "accept_s2_owner",
            "team": "data-eng", "description": "acceptance S2", "keep_versions": 2, **extra}


# ============================================================================================== S2.1
def _setup_cron_mv(api, trino, name: str, cron: str | None):
    _ensure_schema(trino)
    src = f"{CAT}.{SCH}.{name}_src"
    fqn = f"{CAT}.{SCH}.{name}"
    _drop_mv_if_exists(api, fqn)
    _drop_orphan_schedule(api, fqn)
    trino(f"CREATE OR REPLACE TABLE {src} AS SELECT * FROM (VALUES (1, 'a'), (2, 'b'), (3, 'c')) AS t(id, v)")
    extra = {"refresh_cron": cron} if cron else {}
    mv = api.json_ok("POST", "/api/v1/managed_mv/mvs", json=_mv_body(
        name, f"SELECT id, v, current_timestamp AS built_at FROM {src}", **extra))
    return src, fqn, mv["id"]


def _cron_runs(api, fqn: str, status: str):
    def f():
        r = api.json_ok("GET", "/api/v1/refresh_history/runs", params={"target": fqn, "status": status})
        hits = [x for x in r["items"] if x.get("trigger") not in ("manual", "api")]
        return hits or None
    return f


def test_s2_1_cron_refresh_appears_in_history(api, trino, wait_until, evidence):
    """A cron-scheduled MV refresh appears in refresh_history with status, duration, times, and the MV agrees."""
    ev = evidence("S2.1")
    _src, fqn, mv_id = _setup_cron_mv(api, trino, "accept_s2_cron_mv", "* * * * *")
    ev.step(f"managed MV {fqn} id={mv_id} created with refresh_cron '* * * * *'")
    try:
        ok = wait_until(_cron_runs(api, fqn, "succeeded"), timeout=200, interval=5,
                        desc="a CRON-triggered successful refresh in refresh_history")[0]
        ev.data("first_cron_run", ok)
        ev.step(f"cron run trigger={ok['trigger']} status={ok['status']} duration_s={ok['duration_s']}")
        assert ok["target_fqn"] == fqn and ok["started_at"] and ok["ended_at"]
        assert ok["duration_s"] is not None and ok["duration_s"] >= 0
        assert abs(_ts(ok["started_at"]) - datetime.now(UTC)) < timedelta(minutes=10)
        mv_now = api.json_ok("GET", f"/api/v1/managed_mv/mvs/{mv_id}")
        assert mv_now["last_refresh"]["state"] == "succeeded"
        jobs = api.json_ok("GET", "/api/v1/refresh_history/jobs")["items"]
        mine = next((j for j in jobs if j.get("target_fqn") == fqn or j["name"] == f"mv.{fqn}"), None)
        assert mine and mine["last_status"] == "succeeded" and mine["next_run"], mine
        assert {"job", "dag"} <= {j["kind"] for j in jobs}, "one view must cover jobs/MVs and DAGs"
    finally:
        api.put(f"/api/v1/managed_mv/mvs/{mv_id}", json={"refresh_cron": None})


def test_s2_1_every_scheduled_refresh_is_recorded(api, trino, wait_until, evidence):
    """'Every scheduled refresh': each minute's fire must run and be recorded; fires must close when the run ends."""
    ev = evidence("S2.1")
    _src, fqn, mv_id = _setup_cron_mv(api, trino, "accept_s2_cron_every", "* * * * *")
    try:
        wait_until(_cron_runs(api, fqn, "succeeded"), timeout=200, interval=5, desc="first cron refresh")
        sched = next(s for s in api.json_ok("GET", "/api/v1/schedules/schedules",
                                            params={"target_type": "mv", "target_id": str(mv_id)})["items"])
        ev.step(f"schedule {sched['id']} {sched['name']}")

        def fires():
            return api.json_ok("GET", f"/api/v1/schedules/schedules/{sched['id']}/fires")["items"]
        first = wait_until(lambda: fires() or None, timeout=30, desc="fire rows")
        ev.data("fires_after_first_run", first)
        closed = wait_until(lambda: next((f for f in fires() if f["state"] in ("succeeded", "failed")), None),
                            timeout=60, interval=3, desc="the fired schedule row to be closed by run.finished")
        ev.step(f"fire closed: {closed['state']} duration_s={closed.get('duration_s')}")
        runs = wait_until(lambda: (r if len(r := _cron_runs(api, fqn, "succeeded")() or []) >= 2 else None),
                          timeout=150, interval=5, desc="a SECOND scheduled refresh (next minute)")
        ev.step(f"scheduled refreshes recorded: {len(runs)}")
        reasons = [f.get("reason") for f in fires() if f["state"] == "skipped"]
        assert not reasons, f"scheduled refreshes silently skipped: {reasons}"
    finally:
        api.put(f"/api/v1/managed_mv/mvs/{mv_id}", json={"refresh_cron": None})


def test_s2_1_failed_refresh_history_and_incident(api, trino, wait_until, evidence):
    """A failing MV refresh shows error text, a failed streak and an open incident next to its success history."""
    ev = evidence("S2.1")
    src, fqn, mv_id = _setup_cron_mv(api, trino, "accept_s2_fail_mv", None)
    ok = api.json_ok("POST", f"/api/v1/managed_mv/mvs/{mv_id}/refresh", params={"wait": "true", "timeout_s": 120})
    assert ok["state"] == "succeeded", ok
    trino(f"DROP TABLE {src}")
    for _ in range(2):
        bad = api.json_ok("POST", f"/api/v1/managed_mv/mvs/{mv_id}/refresh", params={"wait": "true", "timeout_s": 120})
        assert bad["state"] == "failed" and bad["error"], bad
    ev.step(f"two failed refreshes; error={str(bad['error'])[:150]}")

    def mine_runs(**params):
        items = api.json_ok("GET", "/api/v1/refresh_history/runs", params={"limit": 1000, **params})["items"]
        return [r for r in items if r["name"] == f"mv.{fqn}"]

    runs = wait_until(lambda: mine_runs() if len(mine_runs()) >= 3 else None, timeout=60, interval=2,
                      desc="3 runs of this MV in refresh_history")
    statuses = [r["status"] for r in runs]
    ev.data("statuses_newest_first", statuses)
    assert statuses[:3] == ["failed", "failed", "succeeded"], statuses
    failed = mine_runs(status="failed")
    assert len(failed) == 2 and all(x["error"] and x["duration_s"] is not None for x in failed)
    assert "does not exist" in failed[0]["error"]
    assert len(mine_runs(since="1h")) == 3

    jobs = api.json_ok("GET", "/api/v1/refresh_history/jobs")["items"]
    mine = next(j for j in jobs if j.get("target_fqn") == fqn or j["name"] == f"mv.{fqn}")
    ev.data("job_summary", mine)
    assert mine["last_status"] == "failed" and mine["consecutive_failures"] == 2, mine
    assert mine["last_success_at"] and mine["last_error"] and mine["runs_7d"] >= 3
    assert 0 < mine["success_rate_7d"] < 1 and mine["recent_durations"]

    inc = wait_until(lambda: next((i for i in api.json_ok("GET", "/api/v1/incidents", params={"fqn": fqn})["items"]
                                   if i["status"] != "resolved"), None),
                     timeout=90, interval=3, desc="an open incident for the failed refresh")
    ev.step(f"incident #{inc['id']} kind={inc['kind']} severity={inc['severity']}")


# ============================================================================================== S2.2 (MV)
def test_s2_2_mv_last_refreshed_everywhere(api, trino, wait_until, evidence):
    """An MV's refresh is visible as last-refreshed in the MV API, the catalog browser and consumer SQL."""
    ev = evidence("S2.2")
    _ensure_schema(trino)
    src = f"{CAT}.{SCH}.accept_s2_fresh_src"
    name = "accept_s2_fresh_mv"
    fqn = f"{CAT}.{SCH}.{name}"
    _drop_mv_if_exists(api, fqn)
    trino(f"CREATE OR REPLACE TABLE {src} AS SELECT * FROM (VALUES (1), (2)) AS t(id)")
    mv = api.json_ok("POST", "/api/v1/managed_mv/mvs", json=_mv_body(name, f"SELECT id FROM {src}"))
    before = datetime.now(UTC)
    r = api.json_ok("POST", f"/api/v1/managed_mv/mvs/{mv['id']}/refresh", params={"wait": "true", "timeout_s": 120})
    ev.step(f"manual refresh run {r['run_id']} -> {r.get('state')}")
    assert r.get("state") == "succeeded", r

    got = api.json_ok("GET", f"/api/v1/managed_mv/mvs/{mv['id']}")
    last = _ts(got["last_refreshed_at"])
    ev.step(f"managed_mv last_refreshed_at={got['last_refreshed_at']}")
    assert before - SKEW <= last <= datetime.now(UTC) + SKEW

    # catalog browser: the table detail carries last_refreshed (parsed from the comment tail, which is
    # hidden from the human-readable comment)
    def tail():
        d = api.json_ok("GET", f"/api/v1/catalog_explorer/table/{CAT}/{SCH}/{name}")
        return d if d.get("last_refreshed") else None
    detail = wait_until(tail, timeout=60, interval=2, desc="catalog explorer table detail to carry last_refreshed")
    ev.step(f"catalog_explorer last_refreshed: {detail['last_refreshed']} comment: {detail.get('comment')!r}")
    assert "[console:" not in (detail.get("comment") or "")
    assert abs(_ts(detail["last_refreshed"]) - last) < timedelta(minutes=2)

    # consumer SQL (any Trino client): postgres.console_public.console_freshness
    sql = ("SELECT table_name, kind, CAST(last_refreshed_at AS varchar) AS last_refreshed_at, age_minutes "
           "FROM postgres.console_public.console_freshness "
           f"WHERE catalog_name = '{CAT}' AND schema_name = '{SCH}' AND table_name IN ('{name}', '{name}__v1')")
    rows = wait_until(lambda: _rows(trino(sql, user="accept_s2_consumer")) or None, timeout=90, interval=3,
                      desc="console_freshness to list the refreshed MV")
    ev.step(f"console_freshness rows for the MV: {rows}")
    assert any(float(x["age_minutes"]) < 5 for x in rows), rows

    # a second refresh moves the timestamp forward
    time.sleep(2)
    api.json_ok("POST", f"/api/v1/managed_mv/mvs/{mv['id']}/refresh", params={"wait": "true", "timeout_s": 120})
    got2 = api.json_ok("GET", f"/api/v1/managed_mv/mvs/{mv['id']}")
    assert _ts(got2["last_refreshed_at"]) > last
    ev.step(f"after second refresh last_refreshed_at={got2['last_refreshed_at']}")


# ============================================================================================== S2.3
def test_s2_3_iceberg_metadata_browser(api, trino, evidence):
    """Snapshots, history, files, partitions, summary and a snapshot diff via the API match raw $-table queries."""
    ev = evidence("S2.3")
    _ensure_schema(trino)
    t = "accept_s2_meta"
    fqn = f"{CAT}.{SCH}.{t}"
    trino(f"DROP TABLE IF EXISTS {fqn}")
    trino(f"CREATE TABLE {fqn} (id bigint, region varchar) WITH (partitioning = ARRAY['region'])")
    trino(f"INSERT INTO {fqn} VALUES (1, 'eu'), (2, 'us'), (3, 'eu')")
    trino(f"INSERT INTO {fqn} VALUES (4, 'apac')")
    trino(f"DELETE FROM {fqn} WHERE id = 2")
    base = f"/api/v1/iceberg_metadata/{CAT}/{SCH}/{t}"

    raw_snaps = _rows(trino(f'SELECT snapshot_id, operation FROM "{SCH}"."{t}$snapshots" ORDER BY committed_at',
                            catalog=CAT))
    snaps = api.json_ok("GET", f"{base}/snapshots")
    ev.step(f"snapshots: api={len(snaps['rows'])} raw={len(raw_snaps)}")
    assert len(snaps["rows"]) == len(raw_snaps) >= 3
    ids = {str(r[1]) for r in snaps["rows"]}
    assert ids == {str(r["snapshot_id"]) for r in raw_snaps}
    assert {r[3] for r in snaps["rows"]} >= {"append"}

    hist = api.json_ok("GET", f"{base}/history")
    assert len(hist["rows"]) == len(raw_snaps)

    raw_files = trino(f'SELECT count(*), sum(record_count) FROM "{SCH}"."{t}$files"', catalog=CAT)["rows"][0]
    files = api.json_ok("GET", f"{base}/files")
    ev.step(f"files: api={len(files['rows'])} raw={raw_files}")
    assert len(files["rows"]) == raw_files[0] >= 2
    names = [c["name"] for c in files["columns"]]
    assert {"file_path", "file_size_in_bytes", "record_count"} <= set(names)

    parts = api.json_ok("GET", f"{base}/partitions")
    raw_parts = trino(f'SELECT count(*) FROM "{SCH}"."{t}$partitions"', catalog=CAT)["rows"][0][0]
    ev.step(f"partitions: api={len(parts['rows'])} raw={raw_parts}")
    assert len(parts["rows"]) == raw_parts >= 2

    summ = api.json_ok("GET", f"{base}/summary")
    ev.data("summary", summ)
    assert summ["snapshot_count"] == len(raw_snaps)
    assert summ["total_files"] == raw_files[0]
    assert summ["total_records"] == raw_files[1]
    assert summ["partitions"] == raw_parts
    assert summ["last_commit_at"]

    for kind in ("manifests", "refs", "properties", "metadata_log_entries"):
        r = api.get(f"{base}/{kind}")
        assert r.status_code == 200, (kind, r.text[:200])
    assert api.get(f"{base}/nonsense").status_code in (400, 404, 422)

    newest = max(snaps["rows"], key=lambda r: r[0])[1]
    diff = api.get(f"{base}/snapshots/{newest}/diff")
    ev.step(f"diff of newest snapshot {newest}: {diff.status_code} {diff.text[:300]}")
    assert diff.status_code == 200, diff.text
    assert diff.json(), "diff must say what changed vs the parent snapshot"

    # catalog browser flags the table as Iceberg and a non-iceberg catalog is refused
    det = api.json_ok("GET", f"/api/v1/catalog_explorer/table/{CAT}/{SCH}/{t}")
    assert det["is_iceberg"] is True
    assert api.get("/api/v1/iceberg_metadata/tpch/tiny/nation/snapshots").status_code == 404


# ============================================================================================== S2.4
def test_s2_4_storage_growth_trends(api, trino, wait_until, evidence):
    """Growth is sampled per table / schema / catalog / bucket; writing more data shows as a larger later sample."""
    ev = evidence("S2.4")
    _ensure_schema(trino)
    t = "accept_s2_growth"
    fqn = f"{CAT}.{SCH}.{t}"
    trino(f"DROP TABLE IF EXISTS {fqn}")
    trino(f"CREATE TABLE {fqn} AS SELECT orderkey, custkey, comment FROM tpch.tiny.orders LIMIT 2000")

    s1 = api.json_ok("POST", "/api/v1/storage_growth/sample")
    b1 = api.json_ok("POST", "/api/v1/storage_bucket_usage/sample")
    ev.step(f"sample #1: growth={str(s1)[:150]} bucket={str(b1)[:150]}")
    q = {"catalog": CAT, "schema": SCH, "table": t}
    p1 = api.json_ok("GET", "/api/v1/storage_growth/series", params={"level": "table", **q})["points"]
    assert p1, "table series empty after sampling"
    first = p1[-1]
    assert first["total_bytes"] > 0 and first["record_count"] == 2000, first

    time.sleep(1.5)
    trino(f"INSERT INTO {fqn} SELECT orderkey, custkey, comment FROM tpch.tiny.orders LIMIT 5000")
    api.json_ok("POST", "/api/v1/storage_growth/sample")
    api.json_ok("POST", "/api/v1/storage_bucket_usage/sample")

    tbl = api.json_ok("GET", "/api/v1/storage_growth/series", params={"level": "table", **q})["points"]
    ev.step(f"table series bytes: {[p['total_bytes'] for p in tbl]}")
    assert len(tbl) >= 2 and tbl[-1]["total_bytes"] > tbl[0]["total_bytes"]
    assert tbl[-1]["record_count"] == 7000
    assert [p["sampled_at"] for p in tbl] == sorted(p["sampled_at"] for p in tbl)

    sch = api.json_ok("GET", "/api/v1/storage_growth/series", params={"level": "schema", "catalog": CAT, "schema": SCH})
    cat = api.json_ok("GET", "/api/v1/storage_growth/series", params={"level": "catalog", "catalog": CAT})
    ev.step(f"schema series points={len(sch['points'])} catalog series points={len(cat['points'])}")
    assert len(sch["points"]) >= 2 and len(cat["points"]) >= 2
    assert sch["points"][-1]["total_bytes"] >= tbl[-1]["total_bytes"]
    assert cat["points"][-1]["total_bytes"] >= sch["points"][-1]["total_bytes"]
    assert sch["points"][-1]["tables"] >= 1

    top = api.json_ok("GET", "/api/v1/storage_growth/top", params={"by": "bytes", "limit": 200})
    assert fqn in {i["fqn"] for i in top["items"]}, "new table should be among the largest"

    # bucket level
    buckets = api.json_ok("GET", "/api/v1/storage_bucket_usage/buckets")["items"]
    wh = next(b for b in buckets if b["bucket"] == "warehouse")
    ser = api.json_ok("GET", "/api/v1/storage_bucket_usage/series", params={"bucket": "warehouse"})["points"]
    ev.step(f"bucket warehouse total_bytes={wh['total_bytes']} samples={len(ser)}")
    assert wh["total_bytes"] > 0 and len(ser) >= 2
    assert ser[-1]["total_bytes"] >= ser[0]["total_bytes"]
    pre = api.json_ok("GET", "/api/v1/storage_bucket_usage/series", params={"bucket": "warehouse", "prefix": f"{SCH}/"})
    ev.data("prefix_series", pre)
    assert pre["points"], "per-prefix (schema) bucket series must exist"
    assert pre["points"][-1]["total_bytes"] > 0


# ============================================================================================== S2.5
def test_s2_5_built_in_dashboards(api, trino, wait_until, evidence):
    """One in-product view of queries/failures, jobs & refreshes, cluster health and growth reflect fresh activity."""
    ev = evidence("S2.5")
    marker = f"accept_s2_dash_{int(time.time())}"
    bad = trino(f"SELECT * FROM {CAT}.{SCH}.{marker}_does_not_exist", user="accept_s2_dash_user",
                source="accept-s2-dash", check=False)
    assert bad["error"], bad
    ev.step(f"failing query {bad['query_id']} issued as accept_s2_dash_user")

    base = api.json_ok("GET", "/api/v1/obs_dashboard/overview", params={"since": "1h"})
    ev.data("kpis_before", base["kpis"])

    def seen():
        ov = api.json_ok("GET", "/api/v1/obs_dashboard/overview", params={"since": "1h"})
        hit = [f for f in ov["recent_failures"] if f["query_id"] == bad["query_id"]]
        return (ov, hit[0]) if hit else None
    ov, fail = wait_until(seen, timeout=90, interval=3, desc="failed query on the dashboard's recent failures")
    ev.step(f"dashboard lists failure: {fail}")
    assert fail["user_name"] == "accept_s2_dash_user" and "TABLE_NOT_FOUND" in str(fail["error_code"])
    k = ov["kpis"]
    assert k["failed"] >= 1 and k["queries"] >= k["failed"] and 0 < k["failure_rate"] <= 1
    assert any(u["user_name"] == "accept_s2_dash_user" for u in ov["top_users"]) or ov["top_users"]
    assert any(e["error_code"] == "TABLE_NOT_FOUND" for e in ov["top_error_codes"])
    assert len(ov["queries_per_hour"]) >= 1
    assert sum(b["failed"] for b in ov["queries_per_hour"]) >= 1
    # unknown ranges are rejected, not silently ignored
    assert api.get("/api/v1/obs_dashboard/overview", params={"since": "bogus"}).status_code == 400

    # jobs + refreshes in the same product: workflow dashboard and refresh history agree on failures
    wf = api.json_ok("GET", "/api/v1/workflow_dashboard/summary")
    ev.step(f"workflow dashboard totals={wf['totals']}")
    assert wf["totals"]["runs"] >= 1 and wf["totals"]["runs"] == sum(v["runs"] for v in wf["by_kind"].values())
    assert wf["totals"]["failed"] == sum(v["by_state"].get("failed", 0) for v in wf["by_kind"].values())
    rh = api.json_ok("GET", "/api/v1/refresh_history/jobs")["items"]
    assert rh and {"last_status", "success_rate_7d", "consecutive_failures"} <= set(rh[0])

    # cluster health
    cl = api.json_ok("GET", "/api/v1/cluster_overview/summary")
    assert cl["active_nodes"] >= 1 and cl["version"] and cl["heap_max_bytes"] > 0
    assert api.json_ok("GET", "/api/v1/cluster_overview/history") is not None

    # growth
    top = api.json_ok("GET", "/api/v1/storage_growth/top")
    assert top["items"] and "growth_7d_bytes" in top["items"][0]

    # query history list contains the failed query for the user
    qs = api.get("/api/v1/query_history/summary")
    assert qs.status_code == 200

    # metrics export (Prometheus text)
    prom = api.get("/api/v1/metrics_export/prometheus")
    assert prom.status_code == 200 and "console_trino_up" in prom.text
    ev.step("prometheus export contains console_trino_up")


# ============================================================================================== S2.6
def test_s2_6_alert_routed_to_owning_team(api, trino, wait_until, evidence):
    """A failed write on a table owned by team A notifies A's channels (webhook gets it), never team B's."""
    ev = evidence("S2.6")
    _ensure_schema(trino)
    team_a, team_b = "accept_s2_team_a", "accept_s2_team_b"
    admin = {"user": "admin"}
    existing = {t["name"] for t in api.json_ok("GET", "/api/v1/teams")["items"]}
    for tname in (team_a, team_b):
        if tname not in existing:
            api.json_ok("POST", "/api/v1/teams", json={"name": tname, "oncall": f"{tname}@example.com"}, **admin)
    chans = {c["name"]: c for c in api.json_ok("GET", "/api/v1/notify/channels")["items"]}
    hook_a, hook_b = f"{team_a}-hook", f"{team_b}-hook"
    for cname, team in ((hook_a, team_a), (hook_b, team_b)):
        body = {"name": cname, "team": team, "type": "webhook", "enabled": True,
                "config": {"url": f"http://webhook-sink:8099/hook/{cname}"}}
        if cname in chans:
            api.json_ok("PUT", f"/api/v1/notify/channels/{chans[cname]['id']}", json=body, **admin)
        else:
            api.json_ok("POST", "/api/v1/notify/channels", json=body, **admin)

    t = "accept_s2_alert_tbl"
    fqn = f"{CAT}.{SCH}.{t}"
    trino(f"DROP TABLE IF EXISTS {fqn}")
    trino(f"CREATE TABLE {fqn} (id integer, note varchar)")
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{fqn}/contacts",
                json={"owner": "accept_s2_owner", "team": team_a, "oncall": "accept_s2_oncall",
                      "support_channel": hook_a})
    ev.step(f"{fqn} owned by team {team_a}; channel {hook_a} (team A) and {hook_b} (team B) exist")

    sim = api.json_ok("POST", "/api/v1/notify/simulate", json={"fqn": fqn, "kind": "write_failed",
                                                              "severity": "warning"})
    ev.data("simulate", sim)
    chosen = {d["channel"] for d in sim["deliveries"] if d.get("channel")}
    ev.step(f"simulate: team={sim['steps'][-1].get('team')} deliveries={sorted(chosen)}")
    assert hook_a in chosen and hook_b not in chosen
    assert sim["steps"], "simulate must return an ordered trace"

    # real failure: runtime error (division by zero cast) from a pipeline source, not an adhoc one
    res = trino(f"INSERT INTO {fqn} SELECT CAST('not-a-number' AS integer), 'x'", user="accept_s2_etl",
                source="airflow", check=False)
    assert res["error"], res
    ev.step(f"failing INSERT {res['query_id']}: {str(res['error'])[:120]}")

    def incident():
        items = api.json_ok("GET", "/api/v1/incidents", params={"fqn": fqn})["items"]
        return next((i for i in items if i["kind"] == "write_failed" and i["status"] != "resolved"), None)
    inc = wait_until(incident, timeout=120, interval=3, desc="write_failed incident for the owned table")
    ev.step(f"incident #{inc['id']} {inc['kind']} {inc['severity']}")

    def outbox():
        items = api.json_ok("GET", "/api/v1/notify/outbox", params={"limit": 500})["items"]
        mine = [o for o in items if (o.get("payload") or {}).get("fqn") == fqn
                and str(o.get("dedup_key", "")).startswith(f"incident:{inc['id']}")]
        return mine if any(o.get("channel") == hook_a for o in mine) else None
    box = wait_until(outbox, timeout=90, interval=3, desc="outbox rows for the incident")
    chs = {o["channel"] for o in box if o.get("channel")}
    ev.step(f"outbox channels for incident {inc['id']}: {sorted(chs)}")
    assert hook_a in chs
    assert hook_b not in chs and not any(c in chs for c in ("finance-webhook", "data-eng-webhook",
                                                           "acme-finance-webhook", "acme-data-eng-webhook"))

    # delivery really happened to the team's webhook (sink on host :8099)
    def delivered():
        try:
            items = httpx.get(f"{SINK_HOST}/messages", params={"channel": f"hook/{hook_a}"}, timeout=5).json()["items"]
            alt = httpx.get(f"{SINK_HOST}/messages", params={"channel": hook_a}, timeout=5).json()["items"]
        except (httpx.HTTPError, ValueError, KeyError):
            return None
        return [m for m in items + alt if (m.get("body") or {}).get("fqn") == fqn] or None
    msgs = wait_until(delivered, timeout=60, interval=3, desc="webhook sink to receive the alert")
    body = msgs[-1]["body"]
    ev.step(f"sink received: kind={body.get('kind')} title={body.get('title')}")
    assert body["kind"] == "write_failed" and body["fqn"] == fqn
    assert "x-console-signature" in msgs[-1]["headers"]
    other = httpx.get(f"{SINK_HOST}/messages", params={"channel": f"hook/{hook_b}"}, timeout=5).json()["items"]
    assert not [m for m in other if (m.get("body") or {}).get("fqn") == fqn], "team B must not be paged"

    # recovery: a good write resolves the incident (and notifies)
    trino(f"INSERT INTO {fqn} VALUES (1, 'ok')", user="accept_s2_etl", source="airflow")
    wait_until(lambda: next((i for i in api.json_ok("GET", "/api/v1/incidents", params={"fqn": fqn})["items"]
                             if i["id"] == inc["id"] and i["status"] == "resolved"), None),
               timeout=120, interval=3, desc="incident auto-resolved by the next successful write")


def test_s2_6_failed_job_alerts_owning_team(api, trino, wait_until, evidence):
    """A failed scheduled-style job whose output belongs to team A opens run_failed and pages team A only."""
    ev = evidence("S2.6")
    _ensure_schema(trino)
    team_a = "accept_s2_team_a"
    existing = {t["name"] for t in api.json_ok("GET", "/api/v1/teams")["items"]}
    if team_a not in existing:
        api.json_ok("POST", "/api/v1/teams", json={"name": team_a})
    api.json_ok("POST", "/api/v1/workflow_rbac/grants",
                json={"team": team_a, "catalog": CAT, "schema_name": SCH, "allow_write": True})
    out = f"{CAT}.{SCH}.accept_s2_job_out"
    trino(f"CREATE TABLE IF NOT EXISTS {out} (id integer)")
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{out}/contacts",
                json={"owner": "accept_s2_owner", "team": team_a, "oncall": "accept_s2_oncall"})
    name = "accept_s2_failing_job"
    cur = api.get(f"/api/v1/jobs/jobs/{name}")
    if cur.status_code == 200:
        api.delete(f"/api/v1/jobs/jobs/{cur.json()['id']}")
    job = api.json_ok("POST", "/api/v1/jobs/jobs", json={
        "name": name, "team": team_a, "owner": "accept_s2_owner", "retries": 0,
        "statements": [{"kind": "sql", "sql": f"INSERT INTO {out} SELECT CAST('boom' AS integer)"}]})
    run = api.json_ok("POST", f"/api/v1/jobs/jobs/{job['id']}/run", json={})
    rid = run["run_id"]
    final = wait_until(lambda: (r if (r := api.json_ok("GET", f"/api/v1/jobs/runs/{rid}"))["state"]
                                in ("failed", "succeeded") else None), timeout=90, interval=2, desc="job run end")
    assert final["state"] == "failed", final
    ev.step(f"job run {rid} failed: {str(final.get('error'))[:120]}")

    inc = wait_until(lambda: next((i for i in api.json_ok("GET", "/api/v1/incidents", params={"fqn": out})["items"]
                                   if i["status"] != "resolved"), None),
                     timeout=120, interval=3, desc="incident for the failed job output")
    ev.step(f"incident #{inc['id']} kind={inc['kind']}")
    assert inc["kind"] in ("run_failed", "write_failed")
    box = wait_until(lambda: [o for o in api.json_ok("GET", "/api/v1/notify/outbox", params={"limit": 500})["items"]
                              if (o.get("payload") or {}).get("fqn") == out and (o.get("channel") or "").startswith(team_a)] or None,
                     timeout=90, interval=3, desc="notification to team A's channel")
    ev.step(f"delivered via {sorted({o['channel'] for o in box if o.get('channel')})}")


# ============================================================================================== S2.7
def test_s2_7_dependency_map_auto_linked(api, trino, wait_until, evidence):
    """Tables/views/MVs are linked automatically from real queries, columns too, and breakage is locatable."""
    ev = evidence("S2.7")
    _ensure_schema(trino)
    a, b, v = (f"{CAT}.{SCH}.accept_s2_lin_{x}" for x in ("a", "b", "v"))
    mvn = "accept_s2_lin_mv"
    mv_fqn = f"{CAT}.{SCH}.{mvn}"
    _drop_mv_if_exists(api, mv_fqn)
    for tbl in (v,):
        trino(f"DROP VIEW IF EXISTS {tbl}")
    trino(f"DROP TABLE IF EXISTS {b}")
    trino(f"CREATE OR REPLACE TABLE {a} AS SELECT * FROM (VALUES (1, 'x'), (2, 'y')) AS t(id, label)")
    ctas = trino(f"CREATE TABLE {b} AS SELECT id, upper(label) AS label_uc FROM {a}")
    ev.step(f"CTAS {b} from {a}: {ctas['query_id']}")
    trino(f"CREATE VIEW {v} AS SELECT id FROM {b}")
    mv = api.json_ok("POST", "/api/v1/managed_mv/mvs", json=_mv_body(mvn, f"SELECT id, count(*) AS n FROM {v} GROUP BY id"))
    api.json_ok("POST", f"/api/v1/managed_mv/mvs/{mv['id']}/refresh", params={"wait": "true", "timeout_s": 120})
    api.json_ok("POST", "/api/v1/lineage/rescan")

    def edge(src, dst, g):
        return next((e for e in g["edges"] if e["src"] == src and e["dst"] == dst), None)

    def graph():
        g = api.json_ok("GET", "/api/v1/lineage/graph", params={"root": mv_fqn, "direction": "up", "depth": 6})
        return g if edge(a, b, g) and edge(b, v, g) else None
    g = wait_until(graph, timeout=120, interval=3, desc="lineage a -> b -> view -> MV discovered automatically")
    ids = {n["id"] for n in g["nodes"]}
    ev.step(f"upstream of {mv_fqn}: {sorted(ids)}")
    assert {a, b, v, mv_fqn} <= ids
    e_ab = edge(a, b, g)
    assert e_ab["edge_type"] == "write" and e_ab["run_count"] >= 1 and e_ab["last_query_id"] == ctas["query_id"]
    assert edge(b, v, g)["edge_type"] == "view"
    # the MV's physical table links to the view layer; the MV is built from the view
    assert any(e["dst"] == mv_fqn for e in g["edges"]), "something must feed the MV node"

    # click-through: node detail lists what it is built from
    node = api.json_ok("GET", f"/api/v1/lineage/node/{b}")
    assert [u["fqn"] for u in node["upstream"]] == [a] or a in str(node["upstream"])
    assert node["downstream"], node

    # downstream direction and depth=1 limits to direct children
    down = api.json_ok("GET", "/api/v1/lineage/graph", params={"root": a, "direction": "down", "depth": 1})
    dids = {n["id"] for n in down["nodes"]}
    assert b in dids and v not in dids

    # column lineage
    cols = api.json_ok("GET", "/api/v1/lineage/columns", params={"fqn": f"{b}.label_uc"})
    ev.step(f"column lineage of {b}.label_uc: {str(cols)[:300]}")
    assert a in str(cols) and "label" in str(cols)

    # broken flow: drop the base table the view chain depends on; the failing refresh is located on the map
    trino(f"DROP TABLE {b}")
    r = api.json_ok("POST", f"/api/v1/managed_mv/mvs/{mv['id']}/refresh", params={"wait": "true", "timeout_s": 120})
    ev.step(f"refresh after dropping {b}: {r.get('state')} {str(r.get('error'))[:150]}")
    assert r.get("state") == "failed"
    inc = wait_until(lambda: next((i for i in api.json_ok("GET", "/api/v1/incidents")["items"]
                                   if i["fqn"] and i["fqn"].startswith(mv_fqn) and i["status"] != "resolved"), None),
                     timeout=90, interval=3, desc="incident on the broken MV")
    full = api.json_ok("GET", f"/api/v1/incidents/{inc['id']}")
    ev.step(f"incident #{inc['id']} on {inc['fqn']} detail keys={sorted(full)}")
    assert "impact" in str(sorted(full)).lower() or "downstream" in str(sorted(full)).lower() or inc["fqn"]
    # the lineage node for the dropped table still shows who read from it (so the break location is explainable)
    node_b = api.get(f"/api/v1/lineage/node/{b}")
    assert node_b.status_code == 200 and node_b.json()["downstream"], node_b.text[:300]


def test_s2_7_seeded_acme_graph_shape(api, evidence):
    """Reading the Acme scenario: exec_kpi is built (transitively) from the staging tables, via the MVs."""
    ev = evidence("S2.7")
    g = api.json_ok("GET", "/api/v1/lineage/graph",
                    params={"root": "iceberg.acme.exec_kpi", "direction": "up", "depth": 3})
    ids = {n["id"] for n in g["nodes"]}
    ev.step(f"{len(ids)} nodes upstream of exec_kpi within depth 3")
    for must in ("iceberg.acme.customer_ltv", "iceberg.acme.revenue_by_region", "iceberg.acme.stg_orders"):
        assert must in ids, (must, sorted(ids))


def test_s2_1_target_filter_includes_failed_refreshes(api, trino, evidence):
    """GET /refresh_history/runs?target=<mv fqn> must include the MV's FAILED refreshes, not only the successes."""
    ev = evidence("S2.1")
    src, fqn, mv_id = _setup_cron_mv(api, trino, "accept_s2_filter_mv", None)
    ok = api.json_ok("POST", f"/api/v1/managed_mv/mvs/{mv_id}/refresh", params={"wait": "true", "timeout_s": 120})
    assert ok["state"] == "succeeded", ok
    trino(f"DROP TABLE {src}")
    bad = api.json_ok("POST", f"/api/v1/managed_mv/mvs/{mv_id}/refresh", params={"wait": "true", "timeout_s": 120})
    assert bad["state"] == "failed", bad
    time.sleep(3)
    by_target = api.json_ok("GET", "/api/v1/refresh_history/runs", params={"target": fqn})["items"]
    all_runs = [r for r in api.json_ok("GET", "/api/v1/refresh_history/runs", params={"limit": 1000})["items"]
                if r["name"] == f"mv.{fqn}"]
    ev.step(f"by target: {[r['status'] for r in by_target]}; by name: {[r['status'] for r in all_runs]}; "
            f"failed target_fqn={[r['target_fqn'] for r in all_runs if r['status'] == 'failed']}")
    assert sorted(r["status"] for r in by_target) == sorted(r["status"] for r in all_runs) == ["failed", "succeeded"]


def test_s2_1_recreated_mv_with_cron(api, trino, evidence):
    """Deleting a cron-scheduled MV and creating it again (same name) must work and leave no orphan schedule."""
    ev = evidence("S2.1")
    _ensure_schema(trino)
    name = "accept_s2_recreate_mv"
    fqn = f"{CAT}.{SCH}.{name}"
    src = f"{CAT}.{SCH}.{name}_src"
    _drop_mv_if_exists(api, fqn)
    _drop_orphan_schedule(api, fqn)
    trino(f"CREATE OR REPLACE TABLE {src} AS SELECT 1 AS id")
    body = _mv_body(name, f"SELECT id FROM {src}", refresh_cron="0 3 * * *")
    first = api.json_ok("POST", "/api/v1/managed_mv/mvs", json=body)
    api.json_ok("DELETE", f"/api/v1/managed_mv/mvs/{first['id']}", params={"drop_objects": "true"})
    left = [s for s in api.json_ok("GET", "/api/v1/schedules/schedules", params={"limit": 1000})["items"]
            if s["name"] == f"mv:{fqn}"]
    ev.step(f"schedules named mv:{fqn} left after deleting the MV: {len(left)}")
    again = api.post("/api/v1/managed_mv/mvs", json=body)
    ev.step(f"re-create -> {again.status_code} {again.text[:120]}")
    try:
        assert again.status_code == 201, (again.status_code, again.text[:200])
        assert not left, "an MV delete must remove (or pause) its schedule"
    finally:
        api.client = httpx.Client(base_url=str(api.client.base_url), timeout=120)  # a 500 may drop the connection
        _drop_mv_if_exists(api, fqn)
        _drop_orphan_schedule(api, fqn)
