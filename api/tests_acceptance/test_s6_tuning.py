"""S6.1 Config tuning suggestions: from slow/failing/fragmented workload, the advisor suggests specific changes.

Real workload is generated through the API: (a) an Iceberg table fragmented into many small files and read a few
times -> rule R5 recommends `ALTER TABLE .. EXECUTE optimize` plus target file size, applying it compacts the files;
(b) queries that hit a run-time limit -> rule R3 recommends a specific session property value (not auto-applied,
the API hands back the SQL to copy). Dismiss/idempotency semantics are checked on the same findings.
"""

from __future__ import annotations

import time
from typing import Any

SCHEMA = "accept_s6_tune"
TABLE = "accept_s6_tune_small"
FQN = f"iceberg.{SCHEMA}.{TABLE}"
TUNER = "accept_s6_tuner"


def _run(api, sql: str, *, user: str = TUNER, session: dict[str, Any] | None = None, timeout: float = 120):
    """POST /api/v1/query and page to the end; returns the final page (never raises on query failure)."""
    body = {"sql": sql, "source": "console-acceptance", "client_tags": ["accept"], "max_rows": 1000,
            "session": session}
    res = api.json_ok("POST", "/api/v1/query", json=body, user=user)
    rows = list(res.get("rows") or [])
    deadline = time.monotonic() + timeout
    while res.get("next_token") and not res.get("error") and time.monotonic() < deadline:
        res = api.json_ok("GET", f"/api/v1/query/{res['query_id']}/results",
                          params={"token": res["next_token"], "max_rows": 1000}, user=user)
        rows.extend(res.get("rows") or [])
    res["rows"] = rows
    return res


def _find(api, rule: str, scope: str, status: str | None = None) -> dict[str, Any] | None:
    params = {"status": status} if status else None
    items = api.json_ok("GET", "/api/v1/tuning_advisor/findings", params=params)["items"]
    return next((f for f in items if f["rule_id"] == rule and f["scope_name"] == scope), None)


def _reset_findings(*scopes: str) -> None:
    """Forget this test's findings from earlier runs: a finding applied or dismissed by a previous run stays closed
    until its severity worsens (by design), which would hide the fresh finding this run must observe."""
    from conftest import psql  # noqa: PLC0415
    names = ", ".join("'" + s.replace("'", "''") + "'" for s in scopes)
    psql(f"DELETE FROM console.tuning_advisor_findings WHERE scope_name IN ({names})")


def _file_count(trino) -> int:
    return int(trino(f'SELECT count(*) FROM iceberg.{SCHEMA}."{TABLE}$files"')["rows"][0][0])


def test_small_files_finding_is_specific_and_apply_compacts(api, trino, wait_until, evidence):
    ev = evidence("S6.1")
    _reset_findings(FQN)
    trino(f"DROP TABLE IF EXISTS {FQN}")
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    trino(f"CREATE TABLE {FQN} (id bigint, note varchar)")
    for i in range(24):  # one data file per INSERT
        trino(f"INSERT INTO {FQN} VALUES ({i}, 'row {i}')", user=TUNER)
    before = _file_count(trino)
    ev.step(f"{FQN} fragmented into {before} data files")
    assert before >= 20
    read_ids = [trino(f"SELECT count(*) FROM {FQN} WHERE id >= {i}", user=TUNER)["query_id"] for i in range(32)]
    # R5 only inspects the 15 most-queried tables of the window, so the table must be genuinely hot
    ev.data("read_query_ids", read_ids)

    def finding():
        api.json_ok("POST", "/api/v1/tuning_advisor/run")
        return _find(api, "R5", FQN, "open")

    f = wait_until(finding, timeout=150, interval=5, desc="advisor R5 finding for the fragmented table")
    ev.data("finding", f)
    ev.step(f"finding {f['id']} severity={f['severity']}: {f['title']}")
    # a specific, actionable suggestion rather than generic advice
    ch = f["suggested_change"]
    assert ch["kind"] == "sql" and ch["sql"].replace('"', "") == f"ALTER TABLE {FQN} EXECUTE optimize", ch
    assert "target" in f["recommendation"].lower() and "file" in f["recommendation"].lower()
    assert f["scope_type"] == "table" and str(before) in f["title"]
    # evidence ties the suggestion to the real slow/affected queries
    ev_ids = {e["query_id"] for e in f["evidence"]}
    assert len(ev_ids) >= 3 and ev_ids & set(read_ids), (ev_ids, read_ids)

    # idempotent: running again updates the same finding (same id, no duplicate)
    again = wait_until(lambda: (api.json_ok("POST", "/api/v1/tuning_advisor/run"), _find(api, "R5", FQN, "open"))[1],
                       timeout=60, desc="second run")
    assert again["id"] == f["id"]
    dupes = [x for x in api.json_ok("GET", "/api/v1/tuning_advisor/findings")["items"]
             if x["rule_id"] == "R5" and x["scope_name"] == FQN]
    assert len(dupes) == 1

    # non-admin cannot apply
    denied = api.post(f"/api/v1/tuning_advisor/findings/{f['id']}/apply", user="accept_s6_tuner")
    ev.step(f"apply as non-admin -> {denied.status_code}")
    assert denied.status_code in (401, 403), denied.text

    applied = api.json_ok("POST", f"/api/v1/tuning_advisor/findings/{f['id']}/apply")
    ev.step(f"apply -> {applied['status']} trino query {applied.get('query_id')}")
    assert applied["status"] == "applied" and applied.get("query_id")
    ev.query_id(applied["query_id"])
    after = _file_count(trino)
    ev.step(f"data files {before} -> {after}")
    assert after < before and after <= 2, (before, after)
    assert _find(api, "R5", FQN, "applied")["id"] == f["id"]
    # rows are untouched by the compaction
    assert int(trino(f"SELECT count(*) FROM {FQN}")["rows"][0][0]) == 24


def test_time_limit_failures_yield_session_property_suggestion(api, wait_until, evidence):
    ev = evidence("S6.1")
    _reset_findings(f"{TUNER}/query_max_run_time")
    heavy = "SELECT count(*) FROM tpch.sf100.lineitem a JOIN tpch.sf100.orders b ON a.orderkey = b.orderkey"
    failed = []
    for _ in range(3):
        res = _run(api, heavy, session={"query_max_run_time": "2s"})
        assert res["state"] == "FAILED" and res["error"]["error_name"] == "EXCEEDED_TIME_LIMIT", res
        failed.append(res["query_id"])
    ev.data("failed_query_ids", failed)
    scope = f"{TUNER}/query_max_run_time"

    def finding():
        api.json_ok("POST", "/api/v1/tuning_advisor/run")
        f = _find(api, "R3", scope)
        return f if f and f["status"] == "open" else None

    f = wait_until(finding, timeout=150, interval=5, desc="advisor R3 finding for repeated time-limit failures")
    ev.data("finding", f)
    ch = f["suggested_change"]
    ev.step(f"suggestion: {ch}")
    assert ch["kind"] == "session_property" and ch["name"] == "query_max_run_time"
    assert ch["to"] and ch["to"] != ch["from"] and ch["sql"].startswith("SET SESSION query_max_run_time")
    assert {e["query_id"] for e in f["evidence"]} & set(failed)
    assert len(f["evidence"]) >= 3 and "EXCEEDED_TIME_LIMIT" in f["title"]

    # a change outside the maintenance allowlist is not auto-applied: 400 with the SQL to copy
    r = api.post(f"/api/v1/tuning_advisor/findings/{f['id']}/apply")
    ev.step(f"apply (not allowlisted) -> {r.status_code}")
    assert r.status_code == 400, r.text
    assert r.json()["detail"]["sql"] == ch["sql"]

    # dismissed stays dismissed across re-runs (severity not worse)
    api.json_ok("POST", f"/api/v1/tuning_advisor/findings/{f['id']}/dismiss")
    api.json_ok("POST", "/api/v1/tuning_advisor/run")
    cur = _find(api, "R3", scope)
    assert cur["status"] == "dismissed", cur
    assert _find(api, "R3", scope, "open") is None
    assert _find(api, "R3", scope, "dismissed")["id"] == f["id"]
