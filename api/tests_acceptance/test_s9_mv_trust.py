"""S9.mv_trust: MV trust verdict at a glance, and proof that cron-scheduled MVs keep refreshing.

1. A managed MV on a 1-minute cron completes >= 3 consecutive scheduled refreshes (regression: the cron fired once,
   then every later fire was skipped with 'max_concurrent=1 reached' because the fire never closed).
2. The trust block walks trustworthy -> stale (source moved) -> failing (refresh broken, last good version serves).
3. The Calendar lists the MV's cron occurrences with target_type mv, and the seeded shared-catalog MVs carry trust.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

pytestmark = pytest.mark.acceptance

SCHEMA = "accept_s9"
P = "accept_s9_mvt"
SRC = f"iceberg.{SCHEMA}.{P}_src"
VERDICTS = {"trustworthy", "manual", "refreshing", "stale", "failing"}


def _cleanup(api, trino) -> None:
    for s in api.json_ok("GET", "/api/v1/schedules/schedules", params={"target_type": "mv", "limit": 500})["items"]:
        if P in str(s.get("name")):
            api.delete(f"/api/v1/schedules/schedules/{s['id']}")
    for m in api.json_ok("GET", "/api/v1/managed_mv/mvs")["items"]:
        if m["schema_name"] == SCHEMA and m["name"].startswith(P):
            api.delete(f"/api/v1/managed_mv/mvs/{m['id']}")
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    for (t,) in trino(f"SHOW TABLES FROM iceberg.{SCHEMA} LIKE '{P}%'")["rows"]:
        trino(f'DROP VIEW IF EXISTS iceberg.{SCHEMA}."{t}"', check=False)
        trino(f'DROP TABLE IF EXISTS iceberg.{SCHEMA}."{t}"', check=False)


def _mk(api, name: str, sql: str, **kw) -> dict:
    return api.json_ok("POST", "/api/v1/managed_mv/mvs", json={
        "catalog": "iceberg", "schema": SCHEMA, "name": f"{P}_{name}", "owner": "accept_s9", "team": "data-eng",
        "definition_sql": sql, **kw})


def test_cron_mv_refreshes_three_times_in_a_row(api, trino, wait_until, evidence):
    ev = evidence("S1.3", "S2.1")
    _cleanup(api, trino)
    trino(f"CREATE TABLE {SRC} AS SELECT * FROM (VALUES (1, 10, 1)) AS t(k, v, d)")
    mv = _mk(api, "cron", f"SELECT k, v / d AS v FROM {SRC}", refresh_cron="* * * * *")
    sched = api.json_ok("GET", "/api/v1/schedules/schedules", params={"target_type": "mv", "target_id": str(mv["id"])})
    assert sched["total"] == 1 and sched["items"][0]["cron"] == "* * * * *", sched
    sid = sched["items"][0]["id"]
    assert mv["trust"]["next_refresh_at"] and mv["trust"]["next_refresh_source"]["type"] == "mv", mv["trust"]

    def fires() -> list[dict]:
        return api.json_ok("GET", f"/api/v1/schedules/schedules/{sid}/fires", params={"limit": 50})["items"]

    def consecutive_ok() -> list[dict] | None:
        ok = sorted((f for f in fires() if f["state"] == "succeeded"), key=lambda f: f["scheduled_for"])
        if len(ok) < 3:
            return None
        ts = [datetime.fromisoformat(f["scheduled_for"].replace("Z", "+00:00")) for f in ok]
        for i in range(len(ts) - 2):
            if ts[i + 1] - ts[i] == timedelta(minutes=1) and ts[i + 2] - ts[i + 1] == timedelta(minutes=1):
                return ok[i:i + 3]
        return None

    got = wait_until(consecutive_ok, timeout=420, interval=5, desc="3 consecutive successful cron fires")
    allf = fires()
    ev.data("fires", [(f["scheduled_for"], f["state"], f.get("reason")) for f in allf])
    skipped = [f for f in allf if f["state"] == "skipped" and "max_concurrent" in str(f.get("reason"))]
    assert not skipped, skipped
    assert len(got) == 3
    refs = api.json_ok("GET", f"/api/v1/managed_mv/mvs/{mv['id']}/refreshes")["items"]
    assert sum(1 for r in refs if r["state"] == "succeeded") >= 3, refs

    # the Calendar shows this MV's cron as target_type mv, past fires real and future ones planned
    now = datetime.now(UTC)
    occ = api.json_ok("GET", "/api/v1/calendar/occurrences", params={
        "from": (now - timedelta(minutes=10)).isoformat(), "to": (now + timedelta(minutes=10)).isoformat(),
        "target_type": "mv"})
    mine = [o for o in occ["items"] if str(o["schedule_id"]) == str(sid)] if isinstance(occ, dict) else \
        [o for o in occ if str(o["schedule_id"]) == str(sid)]
    states = {o["state"] for o in mine}
    ev.data("calendar_states", sorted(states))
    assert "succeeded" in states and "planned" in states, states
    assert all(o["target_type"] == "mv" for o in mine)

    api.json_ok("POST", f"/api/v1/schedules/schedules/{sid}/pause")
    t = api.json_ok("GET", f"/api/v1/managed_mv/mvs/{mv['id']}")["trust"]
    assert t["verdict"] in ("manual", "stale"), t  # paused: nothing will refresh it any more
    assert t["next_refresh_at"] is None


def test_trust_walks_trustworthy_stale_failing(api, trino, wait_until, evidence):
    ev = evidence("S2.1")
    _cleanup(api, trino)
    trino(f"CREATE TABLE {SRC} AS SELECT * FROM (VALUES (1, 10, 1)) AS t(k, v, d)")
    mv = _mk(api, "walk", f"SELECT k, v / d AS v FROM {SRC}", refresh_cron="0 6 * * *")
    assert mv["trust"]["verdict"] == "stale" and "never refreshed" in mv["trust"]["reasons"]
    res = api.json_ok("POST", f"/api/v1/managed_mv/mvs/{mv['id']}/refresh", params={"wait": "true", "timeout_s": 120})
    assert res.get("state") == "succeeded", res
    t = api.json_ok("GET", f"/api/v1/managed_mv/mvs/{mv['id']}")["trust"]
    ev.data("trustworthy", t["summary"])
    assert t["verdict"] == "trustworthy" and t["serving_version"] == 1 and t["next_refresh_at"], t
    assert t["summary"].startswith("Fresh, refreshed") and "next refresh" in t["summary"], t["summary"]

    trino(f"INSERT INTO {SRC} VALUES (2, 20, 1)")
    t = wait_until(lambda: (x := api.json_ok("GET", f"/api/v1/managed_mv/mvs/{mv['id']}")["trust"])
                   ["verdict"] == "stale" and x, timeout=60, desc="stale after the source moved")
    ev.data("stale", t["summary"])
    assert t["sources_changed"] is True and "refresh pending" in t["summary"], t["summary"]

    trino(f"INSERT INTO {SRC} VALUES (3, 30, 0)")  # division by zero: the next refresh fails
    api.json_ok("POST", f"/api/v1/managed_mv/mvs/{mv['id']}/refresh", params={"wait": "true", "timeout_s": 120})
    t = api.json_ok("GET", f"/api/v1/managed_mv/mvs/{mv['id']}")["trust"]
    ev.data("failing", t["summary"])
    assert t["verdict"] == "failing" and t["serving_version"] == 1, t
    assert "still serving v1 (last good)" in t["summary"], t["summary"]
    assert [r["v"] for r in trino(f"SELECT v FROM iceberg.{SCHEMA}.{P}_walk ORDER BY k")["rows"]] == [10]


def test_listing_and_seeded_mvs_carry_trust(api, evidence):
    ev = evidence("S2.1")
    items = api.json_ok("GET", "/api/v1/managed_mv/mvs", params={"deep": "true"})["items"]
    assert items
    for m in items:
        assert m["trust"]["verdict"] in VERDICTS and m["trust"]["summary"], m["name"]
    ev.data("verdicts", {m["name"]: m["trust_verdict"] for m in items if m["schema_name"] != SCHEMA})
    scheduled = [m for m in items if m["trust"]["next_refresh_at"]]
    seeded = [m for m in items if m["schema_name"].endswith(("_mart", "_stg", "_raw"))]
    if seeded:  # the shared catalog seed gives its MVs crons; most must report a next refresh
        assert sum(1 for m in seeded if m["trust"]["next_refresh_at"]) >= len(seeded) // 2, [m["name"] for m in seeded]
    assert scheduled or not seeded
