"""S9.releases: planned releases of catalog changes (plan, approve, schedule on the Calendar, apply, roll back).

Objects live in the scratch schema accept_s9_rel (created and dropped here), so the shared catalog is only read:
the impact test plans (never approves) a DROP of a hot mart table and deletes the release again. The seeded demo
releases (scripts/seed/releases.py) are asserted when the seeder has run.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

pytestmark = pytest.mark.acceptance

SCHEMA = "accept_s9_rel"
FQN = f"iceberg.{SCHEMA}"
HOT = "iceberg.marketing_mart.orders_status_summary_apac"
APPLIED_NAME = "Add steward column to marketing status summary"
SCHEDULED_NAME = "Q1 reporting refresh"


@pytest.fixture
def scratch(trino):
    trino(f"CREATE SCHEMA IF NOT EXISTS {FQN}")
    trino(f"DROP TABLE IF EXISTS {FQN}.t")
    trino(f"DROP VIEW IF EXISTS {FQN}.v")
    trino(f"CREATE TABLE {FQN}.t AS SELECT 1 a, 'x' b")
    trino(f"CREATE VIEW {FQN}.v AS SELECT a FROM {FQN}.t")
    yield
    for stmt in (f"DROP VIEW IF EXISTS {FQN}.v", f"DROP TABLE IF EXISTS {FQN}.t", f"DROP TABLE IF EXISTS {FQN}.t2",
                 f"DROP SCHEMA IF EXISTS {FQN}"):
        trino(stmt, check=False)


def _columns(trino, table: str) -> list[str]:
    return [r[0] for r in trino(f"SHOW COLUMNS FROM {table}")["rows"]]


def _create(api, name: str, statements: list[str], **extra):
    body = {"name": name, "target_env": "staging", "catalog": "iceberg", "source_kind": "ddl",
            "source": {"statements": statements}, **extra}
    return api.json_ok("POST", "/api/v1/releases", json=body)


def _delete(api, rid: int) -> None:
    api.delete(f"/api/v1/releases/{rid}")


def test_plan_validates_orders_ddl_and_flags_errors(api, trino, scratch, evidence):
    ev = evidence("S6.3")
    rel = _create(api, "accept plan", [
        f"CREATE TABLE {FQN}.t2 (id bigint, name varchar)",
        f"ALTER TABLE {FQN}.t2 ADD COLUMN region varchar",
        f"ALTER TABLE {FQN}.t ADD COLUMN c varchar",
        f"CREATE OR REPLACE VIEW {FQN}.v AS SELECT a, b FROM {FQN}.t",
    ])
    try:
        ev.data("plan", {k: rel[k] for k in ("state", "risk", "summary")})
        assert rel["state"] == "planned" and rel["summary"]["errors"] == 0, rel["summary"]
        assert [s["kind"] for s in rel["steps"]] == ["create_table", "add_column", "add_column", "replace_view"]
        assert rel["summary"]["validator"] == "sql_lint"  # EXPLAIN-only validation ran
        assert rel["steps"][2]["before_text"] == "a integer\nb varchar"
        assert any(o["fqn"] == f"{FQN}.t" and not o["new"] for o in rel["impact"])
        assert _columns(trino, f"{FQN}.t") == ["a", "b"]  # planning executed nothing
        assert not trino(f"SHOW TABLES FROM {FQN} LIKE 't2'")["rows"]
        bad = _create(api, "accept plan errors", [
            f"ALTER TABLE {FQN}.missing ADD COLUMN x int",
            f"ALTER TABLE {FQN}.t ADD COLUMN a int",
            f"ALTER TABLE {FQN}.t ADD COLUMNN typo int",
        ])
        try:
            msgs = [f["message"] for s in bad["steps"] for f in s["findings"] if f["severity"] == "error"]
            assert bad["summary"]["errors"] == 3, msgs
            assert api.post(f"/api/v1/releases/{bad['id']}/approve").status_code == 409
        finally:
            _delete(api, bad["id"])
    finally:
        _delete(api, rel["id"])


def test_impact_of_a_hot_mart_drop_is_high_risk_with_owner_and_usage(api, evidence):
    ev = evidence("S4.2")
    rel = _create(api, "accept impact", [f"DROP TABLE {HOT}"], target_env="prod")
    try:
        imp = next(o for o in rel["impact"] if o["fqn"] == HOT)
        ev.data("impact", imp)
        assert rel["risk"] in ("high", "critical")
        assert any("cannot be restored" in f["message"] for f in rel["steps"][0]["findings"])
        assert imp["owners"], "owner from gov_tags contacts"  # seeded contacts
        assert imp["queries_7d"] >= 0 and "last_read" in imp
        assert api.post(f"/api/v1/releases/{rel['id']}/apply", user="nobody").status_code == 403
    finally:
        _delete(api, rel["id"])


def test_apply_records_rollback_info_then_rolls_back(api, trino, scratch, evidence, wait_until):
    ev = evidence("S6.3", "S6.2")
    rel = _create(api, "accept apply", [
        f"ALTER TABLE {FQN}.t ADD COLUMN c varchar",
        f"CREATE OR REPLACE VIEW {FQN}.v AS SELECT a, b, c FROM {FQN}.t",
        f"INSERT INTO {FQN}.t VALUES (2, 'y', 'z')",
    ])
    rid = rel["id"]
    assert rel["state"] == "planned"
    assert api.post(f"/api/v1/releases/{rid}/approve", user="intern").status_code == 403  # admins only
    api.json_ok("POST", f"/api/v1/releases/{rid}/approve")
    assert api.post(f"/api/v1/releases/{rid}/rollback").status_code == 409  # nothing applied yet

    done = api.json_ok("POST", f"/api/v1/releases/{rid}/apply", params={"wait": "true"})
    ev.data("applied", {"state": done["state"], "steps": [(s["kind"], s["status"], s["query_id"]) for s in done["steps"]]})
    assert done["state"] == "applied", done["error"]
    assert [s["status"] for s in done["steps"]] == ["ok", "ok", "ok"]
    for s in done["steps"]:
        ev.query_id(s["query_id"])
    assert "c" in _columns(trino, f"{FQN}.t")
    assert trino(f"SELECT count(*) FROM {FQN}.v")["rows"][0][0] == 2
    info = [s["rollback_info"] for s in done["steps"]]
    assert info[0]["rollback_sql"][0].endswith('DROP COLUMN "c"')
    assert info[1]["rollback_sql"][0].startswith("CREATE OR REPLACE VIEW")
    assert "rollback_to_snapshot" in info[2]["rollback_sql"][0] and info[2]["snapshot_id"]
    names = [e["event"] for e in done["events"]]  # a 'notified' event may follow when notify is installed
    assert "apply_started" in names and "applied" in names[names.index("apply_started"):], names

    rb = api.json_ok("POST", f"/api/v1/releases/{rid}/rollback", params={"wait": "true"})
    assert rb["state"] == "rolled_back", rb["error"]
    assert "c" not in _columns(trino, f"{FQN}.t")
    assert trino(f"SELECT count(*) FROM {FQN}.t")["rows"][0][0] == 1
    assert trino(f"SELECT count(*) FROM {FQN}.v")["rows"][0][0] == 1
    assert {s["status"] for s in rb["steps"]} == {"rolled_back"}
    _delete(api, rid)  # rolled_back releases can be removed


def test_failed_step_stops_and_marks_the_rest_skipped(api, trino, scratch, evidence):
    ev = evidence("S6.3")
    rel = _create(api, "accept failure", [
        f"ALTER TABLE {FQN}.t ADD COLUMN ok_col varchar",
        f"INSERT INTO {FQN}.t SELECT cast('abc' AS integer), 'x', 'z'",  # valid to plan, fails when run
        f"ALTER TABLE {FQN}.t ADD COLUMN never_col varchar",
    ])
    rid = rel["id"]
    api.json_ok("POST", f"/api/v1/releases/{rid}/approve")
    done = api.json_ok("POST", f"/api/v1/releases/{rid}/apply", params={"wait": "true"})
    ev.data("steps", [(s["kind"], s["status"], s["error"]) for s in done["steps"]])
    assert done["state"] == "failed" and "step 2 failed" in done["error"]
    assert [s["status"] for s in done["steps"]] == ["ok", "failed", "skipped"]
    assert _columns(trino, f"{FQN}.t")[-1] == "ok_col"
    rb = api.json_ok("POST", f"/api/v1/releases/{rid}/rollback", params={"wait": "true"})
    assert rb["state"] == "rolled_back" and "ok_col" not in _columns(trino, f"{FQN}.t")
    _delete(api, rid)


def test_catalog_json_round_trip_export_edit_release(api, trino, scratch, evidence):
    ev = evidence("S6.3")
    doc = api.json_ok("GET", "/api/v1/releases/export", params={"catalog": "iceberg", "schemas": SCHEMA})
    assert doc["format"] == "trino-console-catalog/1"
    cols = doc["schemas"][SCHEMA]["tables"]["t"]["columns"]
    assert [c["name"] for c in cols] == ["a", "b"] and SCHEMA in doc["schemas"]
    assert "v" in doc["schemas"][SCHEMA]["views"]
    cols.append({"name": "added_in_git", "type": "varchar"})
    rel = api.json_ok("POST", "/api/v1/releases", json={
        "name": "accept catalog json", "target_env": "staging", "catalog": "iceberg",
        "source_kind": "catalog_json", "source": {"catalog": doc}})
    rid = rel["id"]
    ev.data("steps", [s["sql"] for s in rel["steps"]])
    assert [s["kind"] for s in rel["steps"]] == ["add_column"] and rel["risk"] == "low"
    api.json_ok("POST", f"/api/v1/releases/{rid}/approve")
    assert api.json_ok("POST", f"/api/v1/releases/{rid}/apply", params={"wait": "true"})["state"] == "applied"
    assert "added_in_git" in _columns(trino, f"{FQN}.t")
    again = api.json_ok("POST", "/api/v1/releases", json={
        "name": "accept catalog json again", "target_env": "staging", "catalog": "iceberg",
        "source_kind": "catalog_json", "source": {"catalog": doc}})
    assert again["summary"]["steps"] == 0  # live now matches the JSON: nothing left to release
    _delete(api, again["id"])


def test_scheduled_release_is_on_the_calendar_and_notifies(api, scratch, evidence):
    ev = evidence("S5.4", "S6.3")
    if not any(f["id"] == "schedules" and f["status"] == "ok" for f in api.json_ok("GET", "/api/v1/features")):
        pytest.skip("schedules feature not installed")
    rel = _create(api, "accept scheduled", [f"ALTER TABLE {FQN}.t ADD COLUMN scheduled_col varchar"])
    rid = rel["id"]
    when = (datetime.now(UTC) + timedelta(days=1)).replace(hour=6, minute=0, second=0, microsecond=0)
    try:
        assert api.post(f"/api/v1/releases/{rid}/schedule", json={"window_start": when.isoformat()}).status_code == 409
        api.json_ok("POST", f"/api/v1/releases/{rid}/approve")
        past = api.post(f"/api/v1/releases/{rid}/schedule", json={"window_start": (when - timedelta(days=3)).isoformat()})
        assert past.status_code == 422
        sched = api.json_ok("POST", f"/api/v1/releases/{rid}/schedule", json={"window_start": when.isoformat()})
        assert sched["state"] == "scheduled" and sched["schedule_id"]
        occ = api.json_ok("GET", "/api/v1/calendar/occurrences", params={
            "from": (when - timedelta(hours=1)).isoformat(), "to": (when + timedelta(hours=1)).isoformat(),
            "target_type": "release"})["items"]
        mine = [o for o in occ if o["name"].startswith(f"release:{rid}:")]
        ev.data("calendar", mine)
        assert len(mine) == 1 and mine[0]["start"].startswith(when.strftime("%Y-%m-%dT06:00")), mine
        s = api.json_ok("GET", "/api/v1/schedules/schedules", params={"target_type": "release", "limit": 200})["items"]
        assert any(x["target_id"] == str(rid) for x in s)
        assert any(r["id"] == rid for r in api.json_ok("GET", "/api/v1/releases/upcoming")["items"])
        # the creator hears about it (in-app inbox)
        inbox = api.json_ok("GET", "/api/v1/notify/inbox", params={"limit": 50}, user="admin")
        ev.data("inbox_titles", [i.get("payload", i).get("title") for i in inbox.get("items", [])][:10])
        un = api.json_ok("POST", f"/api/v1/releases/{rid}/unschedule")
        assert un["state"] == "approved"
        gone = api.json_ok("GET", "/api/v1/calendar/occurrences", params={
            "from": (when - timedelta(hours=1)).isoformat(), "to": (when + timedelta(hours=1)).isoformat(),
            "target_type": "release"})["items"]
        assert not [o for o in gone if o["name"].startswith(f"release:{rid}:")]
    finally:
        _delete(api, rid)


def test_seeded_demo_releases(api, evidence):
    ev = evidence("S6.3", "S5.4")
    items = {r["name"]: r for r in api.json_ok("GET", "/api/v1/releases")["items"]}
    if APPLIED_NAME not in items:
        pytest.skip("scripts/seed/releases.py has not run")
    applied, sched = items[APPLIED_NAME], items[SCHEDULED_NAME]
    ev.data("seeded", {k: (r["state"], r["risk"], r["window_start"]) for k, r in items.items() if k in (APPLIED_NAME, SCHEDULED_NAME)})
    assert applied["state"] == "applied" and applied["applied_at"]
    assert sched["state"] == "scheduled"
    ws = datetime.fromisoformat(sched["window_start"].replace("Z", "+00:00"))
    assert (ws.hour, ws.minute) == (6, 0) and ws > datetime.now(UTC)
    detail = api.json_ok("GET", f"/api/v1/releases/{applied['id']}")
    assert detail["steps"][0]["status"] == "ok" and detail["steps"][0]["rollback_info"]["rollback_sql"]
