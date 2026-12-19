"""Wishlist section 4, Data reliability (SRE for data): live acceptance tests.

S4.1 subscribe to upstream failures (notifications follow lineage), S4.2 impact analysis on failure,
S4.3 freshness SLAs, S4.4 focus quality where usage is highest, S4.5 health score per table / data product.
All objects are prefixed accept_s4_ and live in iceberg.accept_s4 (the Acme Retail scenario is only read).
Users are accept_s4_* too, so inbox / subscription assertions never touch real people.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest

SCHEMA = "accept_s4"
ETL_SOURCE = "accept-s4-etl"  # not an ad hoc source, so a failed write opens a write_failed incident
ETL_USER = "accept_s4_etl"
BAD_INSERT = "SELECT CAST(s AS bigint), s FROM (VALUES 'abc') t(s)"  # runtime cast error -> failed write


def fq(base: str) -> str:
    return f"iceberg.{SCHEMA}.accept_s4_{base}"


def tbl(base: str) -> str:
    return f"accept_s4_{base}"


# ---------------------------------------------------------------------------------------------- shared helpers
def make_table(trino, base: str, rows: int = 1) -> str:
    """Create iceberg.accept_s4.accept_s4_<base>(id bigint, s varchar), insert `rows` rows as the etl user."""
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    name = fq(base)
    trino(f"CREATE TABLE IF NOT EXISTS {name} (id bigint, s varchar)")
    if rows:
        good_insert(trino, name, rows)
    return name


def good_insert(trino, name: str, rows: int = 1) -> dict:
    return trino(f"INSERT INTO {name} SELECT x, 'ok' FROM UNNEST(sequence(1, {rows})) t(x)",
                 user=ETL_USER, source=ETL_SOURCE)


def bad_insert(trino, name: str) -> dict:
    res = trino(f"INSERT INTO {name} {BAD_INSERT}", user=ETL_USER, source=ETL_SOURCE, check=False)
    assert res["state"] == "FAILED", res
    return res


def make_view(trino, base: str, over: str) -> str:
    name = fq(base)
    trino(f"CREATE OR REPLACE VIEW {name} AS SELECT id, s FROM {over}")
    return name


def rescan(api) -> dict:
    return api.json_ok("POST", "/api/v1/lineage/rescan")


def clean_incidents(api, fqns: list[str]) -> None:
    """Resolve leftovers of a previous run so a new failure opens a fresh incident."""
    for f in fqns:
        for inc in api.json_ok("GET", "/api/v1/incidents", params={"fqn": f, "status": "active"})["items"]:
            api.post(f"/api/v1/incidents/{inc['id']}/resolve", params={"resolution": "acceptance cleanup"})


def clean_subs(api, subjects: list[str]) -> None:
    for s in api.json_ok("GET", "/api/v1/subscriptions/subs")["items"]:
        if s["subject_fqn"] in subjects:
            api.delete(f"/api/v1/subscriptions/subs/{s['id']}")


def inbox(api, user: str) -> list[dict]:
    return api.json_ok("GET", "/api/v1/notify/inbox", params={"limit": 200}, user=user)["items"]


def subscribe(api, user: str, subject: str, **kw) -> dict:
    r = api.post("/api/v1/subscriptions/subs", json={"subject_fqn": subject, **kw}, user=user)
    assert r.status_code == 201, r.text
    return r.json()


def find_incident(api, fqn: str, kind: str | None = None, status: str = "active") -> dict | None:
    params = {"fqn": fqn, "status": status}
    if kind:
        params["kind"] = kind
    items = api.json_ok("GET", "/api/v1/incidents", params=params)["items"]
    return items[0] if items else None


# ============================================================================================== S4.1
def build_chain(trino, api):
    src = make_table(trino, "s41_src")
    mid = make_view(trino, "s41_mid", src)
    top = make_view(trino, "s41_top", mid)
    other = make_table(trino, "s41_unrelated")
    rescan(api)
    return src, mid, top, other


def test_subscriber_notified_once_following_lineage_on_failed_write(api, trino, wait_until, evidence):
    ev = evidence("S4.1", "TOP2")
    src, mid, top, other = build_chain(trino, api)
    clean_incidents(api, [src, mid, top, other])
    clean_subs(api, [src, mid, top, other])

    graph = api.json_ok("GET", "/api/v1/lineage/graph", params={"root": src, "direction": "down", "depth": 5})
    ev.step(f"lineage downstream of {src} contains the chain: {sorted(str(n.get('id', n)) for n in graph['nodes'])}")
    ids = {str(n.get("id") or n.get("fqn")) for n in graph["nodes"]}
    assert {src, mid, top} <= ids, graph

    # U subscribes to the top view only; three bystanders: unrelated table, include_upstream=false, deleted sub
    sub = subscribe(api, "accept_s4_sub", top)
    subscribe(api, "accept_s4_other", other)
    subscribe(api, "accept_s4_direct_only", top, include_upstream=False)
    gone = subscribe(api, "accept_s4_gone", top)
    assert api.delete(f"/api/v1/subscriptions/subs/{gone['id']}", user="accept_s4_gone").status_code == 200
    ev.step(f"subscriptions: sub {sub['id']} (accept_s4_sub on {top}), bystanders created, one deleted")
    mine = api.json_ok("GET", "/api/v1/subscriptions/mine", user="accept_s4_sub")
    assert [s["subject_fqn"] for s in mine["items"]] == [top]

    sim = api.json_ok("POST", "/api/v1/subscriptions/simulate", json={"fqn": src, "kind": "write_failed"})
    who = {i["subscriber"]: i for i in sim["items"]}
    ev.data("simulate", sim)
    assert "accept_s4_sub" in who, sim
    sim_path = who["accept_s4_sub"]["path"]
    assert sim_path[0] == src and sim_path[-1] == top, sim  # the path runs from the failing table to the view
    for nobody in ("accept_s4_other", "accept_s4_direct_only", "accept_s4_gone"):
        assert nobody not in who, sim

    before = {u: len(inbox(api, u)) for u in ("accept_s4_sub", "accept_s4_other", "accept_s4_direct_only",
                                              "accept_s4_gone")}
    failed = bad_insert(trino, src)
    ev.step(f"failed INSERT into {src}: {failed['query_id']} {failed['error']['message']}")

    def notified():
        new = inbox(api, "accept_s4_sub")[: max(0, len(inbox(api, "accept_s4_sub")) - before["accept_s4_sub"])]
        return [n for n in new if src in (n["title"] or "")]

    got = wait_until(notified, timeout=90, interval=3, desc="subscriber inbox to receive the upstream failure")
    note = got[0]
    ev.step(f"inbox note for accept_s4_sub: {note['title']!r} body={note['body']!r}")
    ev.data("note", note)
    assert note["title"] == f"Upstream {src} write_failed"
    assert " -> ".join(sim_path) in note["body"], note
    assert note["body"].startswith(src) and top in note["body"].splitlines()[0], note
    assert "Cannot cast" in note["body"]  # the failure detail travels with the lineage path

    time.sleep(15)  # a duplicate would have arrived by now (outbox + incidents poll every few seconds)
    after = inbox(api, "accept_s4_sub")
    mine_notes = [n for n in after[: len(after) - before["accept_s4_sub"]] if src in (n["title"] or "")
                  and not n["title"].startswith("Resolved")]
    assert len(mine_notes) == 1, f"expected exactly one notification, got {mine_notes}"
    for quiet in ("accept_s4_other", "accept_s4_direct_only", "accept_s4_gone"):
        assert len(inbox(api, quiet)) == before[quiet], f"{quiet} must receive nothing"

    # recovery: a later successful write resolves the incident and the subscriber gets a resolved note
    resolved_before = len([n for n in inbox(api, "accept_s4_sub") if (n["title"] or "").startswith("Resolved:")])
    good_insert(trino, src)
    resolved = wait_until(
        lambda: [n for n in inbox(api, "accept_s4_sub") if (n["title"] or "").startswith("Resolved: upstream")
                 and src in n["title"]] if len([n for n in inbox(api, "accept_s4_sub")
                                                if (n["title"] or "").startswith("Resolved:")]) > resolved_before
        else None,
        timeout=90, interval=3, desc="resolved note to the subscriber")
    ev.step(f"resolved note: {resolved[0]['title']!r}")
    assert find_incident(api, src, "write_failed") is None


def test_subscriber_notified_when_job_writing_upstream_table_fails(api, trino, wait_until, evidence):
    ev = evidence("S4.1", "TOP2")
    src = make_table(trino, "s41_jobsrc")
    mid = make_view(trino, "s41_jobmid", src)
    rescan(api)
    clean_incidents(api, [src, mid])
    clean_subs(api, [src, mid])
    sub = subscribe(api, "accept_s4_jobsub", mid)
    ev.step(f"accept_s4_jobsub subscribed to view {mid} (depends on {src}), sub id {sub['id']}")

    job_name = "accept_s4_failing_job"
    old = api.get(f"/api/v1/jobs/jobs/{job_name}")
    if old.status_code == 200:
        api.delete(f"/api/v1/jobs/jobs/{old.json()['id']}")
    job = api.post("/api/v1/jobs/jobs", json={
        "name": job_name, "team": None, "owner": ETL_USER,
        "statements": [{"kind": "sql", "sql": f"INSERT INTO {src} {BAD_INSERT}"}],
    })
    assert job.status_code == 201, job.text
    job = job.json()
    before = len(inbox(api, "accept_s4_jobsub"))
    run = api.json_ok("POST", f"/api/v1/jobs/jobs/{job['id']}/run", user=ETL_USER)
    ev.step(f"job {job['id']} run {run['run_id']} started")

    def run_failed():
        r = api.json_ok("GET", f"/api/v1/jobs/runs/{run['run_id']}")
        return r if r["state"] in ("failed", "succeeded") else None

    final = wait_until(run_failed, timeout=90, interval=2, desc="job run to finish")
    assert final["state"] == "failed", final

    def notified():
        items = inbox(api, "accept_s4_jobsub")
        return [n for n in items[: len(items) - before]
                if src in (n["title"] or "") and n["title"].startswith("Upstream")]

    notes = wait_until(notified, timeout=90, interval=3, desc="subscriber notified of the failed job")
    ev.data("notes", notes)
    for n in notes:
        assert f"{src} -> {mid}" in n["body"], n
    api.delete(f"/api/v1/jobs/jobs/{job['id']}")


# ============================================================================================== S4.2
def test_impact_analysis_lists_downstream_consumers_and_owners(api, trino, wait_until, evidence):
    ev = evidence("S4.2", "TOP2")
    src = make_table(trino, "s42_src")
    mid = make_view(trino, "s42_mid", src)
    top = make_view(trino, "s42_top", mid)
    rescan(api)
    clean_incidents(api, [src])

    for f, owner in ((mid, "accept_s4_mid_owner"), (top, "accept_s4_top_owner")):
        r = api.put(f"/api/v1/gov_tags/objects/{f}/contacts", json={"owner": owner})
        assert r.status_code == 200, r.text
    # the same owner on two objects must be deduplicated
    api.put(f"/api/v1/gov_tags/objects/{src}/contacts", json={"owner": "accept_s4_top_owner"})

    cname = "accept_s4_tableau"
    for c in api.json_ok("GET", "/api/v1/impact_analysis/consumers")["items"]:
        if c["name"] == cname:
            api.delete(f"/api/v1/impact_analysis/consumers/{c['id']}")
    reg = api.post("/api/v1/impact_analysis/consumers", json={
        "name": cname, "kind": "dashboard", "match_client_tag": "^accept_s4_tableau$",
        "audience_scope": "external", "audience_size": 500, "owner": "accept_s4_bi_owner"})
    assert reg.status_code == 201, reg.text

    # a dashboard reads the top view, and an unregistered app reads the mid view
    trino(f"SELECT count(*) FROM {top}", user="accept_s4_bi", source="accept-s4-bi",
          client_tags=["accept_s4_tableau"])
    trino(f"SELECT count(*) FROM {mid}", user="accept_s4_app", source="accept-s4-mystery-app",
          client_tags=["accept_s4_mystery"])

    def impact():
        r = api.json_ok("GET", f"/api/v1/impact_analysis/{src}", params={"depth": 5})
        names = {c["name"] for c in r["consumers"]}
        return r if cname in names and any(c["discovered"] for c in r["consumers"]) else None

    res = wait_until(impact, timeout=90, interval=3, desc="consumers to appear after the reads")
    ev.data("impact", res)
    nodes = {n["fqn"]: n for n in res["downstream"]}
    ev.step(f"downstream of {src}: " + ", ".join(f"{k} d={v['distance']}" for k, v in nodes.items()))
    assert nodes[mid]["kind"] == "view" and nodes[mid]["owner"] == "accept_s4_mid_owner"
    assert nodes[top]["owner"] == "accept_s4_top_owner"
    assert res["owners"].count("accept_s4_top_owner") == 1, res["owners"]  # deduplicated
    assert {"accept_s4_mid_owner", "accept_s4_top_owner", "accept_s4_bi_owner"} <= set(res["owners"])
    dash = next(c for c in res["consumers"] if c["name"] == cname)
    assert dash["kind"] == "dashboard" and not dash["discovered"] and dash["matched_by"] == ["match_client_tag"]
    mystery = [c for c in res["consumers"] if c["discovered"] and "accept-s4-mystery-app" in c["name"]]
    assert mystery, res["consumers"]

    rep = api.post(f"/api/v1/impact_analysis/report/{src}")
    assert rep.status_code == 200 and "text/markdown" in rep.headers["content-type"]
    for needle in (mid, top, cname, "accept_s4_mid_owner", "accept_s4_bi_owner"):
        assert needle in rep.text, needle

    # failure view: an incident on src carries the downstream impact
    bad_insert(trino, src)
    inc = wait_until(lambda: find_incident(api, src, "write_failed"), timeout=60, interval=3,
                     desc="write_failed incident on the source")
    detail = api.json_ok("GET", f"/api/v1/incidents/{inc['id']}")
    impacted = {i["fqn"] for i in detail["impact"]}
    ev.step(f"incident {inc['id']} impact list: {sorted(impacted)}")
    assert {mid, top} <= impacted, detail
    good_insert(trino, src)
    unknown = api.get("/api/v1/impact_analysis/iceberg.accept_s4.accept_s4_does_not_exist")
    assert unknown.status_code == 404

    # last, so the findings above are still exercised: a view over a view is two hops away (spec: distances 1, 2)
    assert (nodes[mid]["distance"], nodes[top]["distance"]) == (1, 2), (
        f"{src} -> {mid} -> {top} should be distances 1,2 but the lineage has a spurious direct edge: "
        f"{[(k, v['distance']) for k, v in nodes.items()]}")


# ============================================================================================== S4.3
def utc_hhmm(dt: datetime) -> str:
    return dt.strftime("%H:%M:00")


def upsert_sla(api, fqn: str, **spec) -> dict:
    for s in api.json_ok("GET", "/api/v1/freshness_sla/slas")["items"]:
        if s["fqn"] == fqn:
            api.delete(f"/api/v1/freshness_sla/slas/{s['id']}")
    r = api.post("/api/v1/freshness_sla/slas", json={"fqn": fqn, **spec})
    assert r.status_code in (200, 201), r.text
    return r.json()


def wait_known(api, wait_until, fqn: str) -> None:
    """The SLA evaluator reads the freshness record, which the event feeder writes a few seconds after the write."""
    c, sch, t = fqn.split(".")
    wait_until(lambda: api.get(f"/api/v1/freshness/{c}/{sch}/{t}").status_code == 200, timeout=90, interval=2,
               desc=f"freshness record for {fqn}")


def sla_status(api, fqn: str) -> dict | None:
    return next((s for s in api.json_ok("GET", "/api/v1/freshness_sla/status")["items"] if s["fqn"] == fqn), None)


def test_freshness_sla_breach_alerts_owner_and_subscribers_then_recovers(api, trino, wait_until, evidence):
    ev = evidence("S4.3", "TOP2")
    run = uuid.uuid4().hex[:6]  # a fresh table per run: freshness state of an old table would be stale
    age_t = make_table(trino, f"s43_maxage_{run}")
    daily_t = make_table(trino, f"s43_daily_{run}")
    clean_incidents(api, [age_t, daily_t])
    clean_subs(api, [age_t, daily_t])
    api.put(f"/api/v1/gov_tags/objects/{age_t}/contacts", json={"owner": "accept_s4_sla_owner"})
    subscribe(api, "accept_s4_sla_sub", age_t)
    before = {u: len(inbox(api, u)) for u in ("accept_s4_sla_owner", "accept_s4_sla_sub")}

    now = datetime.now(UTC)
    deadline = (now + timedelta(minutes=1)).replace(second=0, microsecond=0)  # "updated by HH:MM daily", a minute ahead
    sla_age = upsert_sla(api, age_t, kind="max_age", max_age_minutes=1, owner="accept_s4_sla_owner")
    sla_day = upsert_sla(api, daily_t, kind="daily_by", deadline_time=utc_hhmm(deadline), tz="UTC",
                         owner="accept_s4_sla_owner")
    ev.step(f"SLAs: {age_t} max_age 1min (id {sla_age['id']}); {daily_t} daily_by {utc_hhmm(deadline)} UTC "
            f"(id {sla_day['id']})")
    wait_known(api, wait_until, age_t)
    wait_known(api, wait_until, daily_t)
    api.json_ok("POST", f"/api/v1/freshness_sla/slas/{sla_age['id']}/evaluate")
    st = sla_status(api, age_t)
    assert st and st["state"] in ("ok", "at_risk"), st  # freshly written: not breached

    # wait for both deadlines to pass without a write
    wait_until(lambda: datetime.now(UTC) > deadline + timedelta(seconds=5)
               and datetime.now(UTC) > now + timedelta(seconds=75), timeout=150, interval=2,
               desc="max_age (61s) and the daily deadline to pass")
    for sla in (sla_age, sla_day):
        res = api.json_ok("POST", f"/api/v1/freshness_sla/slas/{sla['id']}/evaluate")
        ev.step(f"evaluate SLA {sla['id']}: {res}")
    assert sla_status(api, age_t)["state"] == "breached", sla_status(api, age_t)
    # daily_by: the table was last written BEFORE today's deadline, so today's deadline was met ("05:30 today is ok")
    day = sla_status(api, daily_t)
    ev.step(f"daily_by status after the deadline passed: {day}")
    assert day["state"] == "ok" and day["due_at"].startswith((deadline + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")), day

    # evaluating again must not create a second breach / incident
    api.json_ok("POST", f"/api/v1/freshness_sla/slas/{sla_age['id']}/evaluate")
    breaches = api.json_ok("GET", "/api/v1/freshness_sla/breaches", params={"fqn": age_t, "open_only": "true"})
    assert breaches["total"] == 1, breaches
    incs = [i for i in api.json_ok("GET", "/api/v1/incidents", params={"fqn": age_t, "kind": "sla_breach"})["items"]
            if i["status"] != "resolved"]
    assert len(incs) == 1, incs
    ev.step(f"one open breach and one sla_breach incident ({incs[0]['id']}) for {age_t}")

    def alerted():
        out = {}
        for u in ("accept_s4_sla_owner", "accept_s4_sla_sub"):
            items = inbox(api, u)
            new = items[: len(items) - before[u]]
            out[u] = [n for n in new if age_t in (n["title"] or "") + (n["body"] or "")]
        return out if all(out.values()) else None

    notes = wait_until(alerted, timeout=90, interval=3, desc="owner and subscriber to be alerted of the breach")
    ev.data("alerts", notes)

    # a write recovers it: breach closed, incident resolved
    good_insert(trino, age_t)
    good_insert(trino, daily_t)
    wait_until(lambda: api.json_ok("POST", f"/api/v1/freshness_sla/slas/{sla_age['id']}/evaluate")
               and sla_status(api, age_t)["state"] in ("ok", "at_risk"), timeout=90, interval=3,
               desc="SLA to recover after a write")
    api.json_ok("POST", f"/api/v1/freshness_sla/slas/{sla_day['id']}/evaluate")
    assert sla_status(api, daily_t)["state"] == "ok"
    assert api.json_ok("GET", "/api/v1/freshness_sla/breaches",
                       params={"fqn": age_t, "open_only": "true"})["total"] == 0
    wait_until(lambda: find_incident(api, age_t, "sla_breach") is None, timeout=60, interval=3,
               desc="sla_breach incident to resolve")


# ============================================================================================== S4.4
def test_quality_attention_ranked_by_usage(api, trino, wait_until, evidence):
    ev = evidence("S4.4")
    run = uuid.uuid4().hex[:6]  # usage accumulates for 30 days, so a rerun needs fresh tables
    hot = make_table(trino, f"s44_hot_{run}", rows=3)
    cold = make_table(trino, f"s44_cold_{run}", rows=3)
    clean_incidents(api, [hot, cold])
    checks = {}
    for t in (hot, cold):
        for c in api.json_ok("GET", "/api/v1/quality_checks/checks", params={"fqn": t})["items"]:
            api.delete(f"/api/v1/quality_checks/checks/{c['id']}")
        r = api.post("/api/v1/quality_checks/checks", json={
            "fqn": t, "name": "accept_s4_rowcount", "kind": "row_count_min", "params": {"min": 1000000},
            "severity": "critical", "owner": "accept_s4_dq"})
        assert r.status_code == 201, r.text
        checks[t] = r.json()

    # the hot table is read 6 times by 3 users, the cold one once
    for i in range(6):
        trino(f"SELECT count(*) FROM {hot}", user=f"accept_s4_reader{i % 3}", source="accept-s4-bi")
    trino(f"SELECT count(*) FROM {cold}", user="accept_s4_reader0", source="accept-s4-bi")
    for t, c in checks.items():  # checks (run by the console itself) must not count as usage
        run = api.json_ok("POST", f"/api/v1/quality_checks/checks/{c['id']}/run")
        ev.step(f"check {c['id']} on {t}: {run.get('status')} observed={run.get('observed_value')}")
        assert run["status"] == "fail", run

    def ranked():
        top = api.json_ok("GET", "/api/v1/usage/tables/top", params={"by": "queries", "limit": 500})["items"]
        pos = {r["fqn"]: r for r in top}
        return pos if hot in pos and cold in pos and pos[hot]["queries"] >= 6 else None

    pos = wait_until(ranked, timeout=90, interval=3, desc="usage ingest of the reads")
    assert pos[hot]["queries"] > pos[cold]["queries"]
    cold_before = pos[cold]["queries"]
    for c in checks.values():  # more check runs (console-issued SELECTs on the tables) must not add usage
        for _ in range(2):
            api.json_ok("POST", f"/api/v1/quality_checks/checks/{c['id']}/run")
    time.sleep(20)  # > the usage ingest poll interval
    again = {r["fqn"]: r for r in api.json_ok("GET", "/api/v1/usage/tables/top",
                                              params={"by": "queries", "limit": 500})["items"]}
    assert again[cold]["queries"] == cold_before, f"quality-check queries must be excluded: {again[cold]}"
    assert again[hot]["queries"] == pos[hot]["queries"]
    assert pos[hot]["distinct_users"] == 3
    order = [r for r in api.json_ok("GET", "/api/v1/usage/tables/top", params={"limit": 500})["items"]
             if r["fqn"] in (hot, cold)]
    assert [r["fqn"] for r in order] == [hot, cold]
    ev.step(f"usage ranking: {[(r['fqn'], r['queries'], r['distinct_users']) for r in order]}")

    summary = {s["fqn"]: s for s in api.json_ok("GET", "/api/v1/quality_checks/summary")["items"]}
    assert summary[hot]["failing"] >= 1 and summary[cold]["failing"] >= 1
    inc_hot = wait_until(lambda: find_incident(api, hot, "quality_fail"), timeout=30, desc="quality incident (hot)")
    assert inc_hot["severity"] == "critical"
    assert find_incident(api, cold, "quality_fail")

    # on-call attention list: failing tables sorted by usage puts the hot table first
    failing = sorted((f for f, s in summary.items() if f in (hot, cold) and s["failing"]),
                     key=lambda f: -pos[f]["queries"])
    assert failing == [hot, cold]
    pop = api.json_ok("GET", "/api/v1/usage/popularity", params={"fqns": f"{hot},{cold}"})
    ev.data("popularity", pop)
    ev.data("summary", {k: summary[k] for k in (hot, cold)})


# ============================================================================================== S4.5
def test_health_score_combines_freshness_quality_failures_and_usage(api, trino, wait_until, evidence):
    ev = evidence("S4.5")
    run = uuid.uuid4().hex[:6]  # failed writes stay in the 7-day window, so a rerun needs fresh tables
    good = make_table(trino, f"s45_good_{run}", rows=2)
    badt = make_table(trino, f"s45_bad_{run}", rows=2)
    for t in (good, badt):
        clean_incidents(api, [t])
        for c in api.json_ok("GET", "/api/v1/quality_checks/checks", params={"fqn": t})["items"]:
            api.delete(f"/api/v1/quality_checks/checks/{c['id']}")
        upsert_sla(api, t, kind="max_age", max_age_minutes=60, owner="accept_s4_hs")
        r = api.post("/api/v1/quality_checks/checks", json={
            "fqn": t, "name": "accept_s4_nonempty", "kind": "row_count_min", "params": {"min": 1}})
        assert r.status_code == 201, r.text
        assert api.json_ok("POST", f"/api/v1/quality_checks/checks/{r.json()['id']}/run")["status"] == "pass"
    for i in range(4):
        trino(f"SELECT count(*) FROM {good}", user=f"accept_s4_hr{i % 2}", source="accept-s4-bi")

    for t in (good, badt):
        wait_known(api, wait_until, t)
    for sla in api.json_ok("GET", "/api/v1/freshness_sla/slas")["items"]:
        if sla["fqn"] in (good, badt):
            api.json_ok("POST", f"/api/v1/freshness_sla/slas/{sla['id']}/evaluate")
        assert sla_status(api, sla["fqn"])["state"] == "ok" if sla["fqn"] in (good, badt) else True

    weights = api.json_ok("GET", "/api/v1/health_score/settings")["weights"]
    try:
        def recompute_and_get(fqn, until=None):
            # PUT settings recomputes all snapshots immediately (the worker only runs every 5 minutes)
            api.json_ok("PUT", "/api/v1/health_score/settings", json=weights)
            r = api.get(f"/api/v1/health_score/tables/{fqn}")
            if r.status_code != 200:
                return None
            body = r.json()
            return body if until is None or until(body) else None

        healthy = wait_until(lambda: recompute_and_get(good, lambda b: b["usage_weight"] >= 4), timeout=90,
                             interval=4, desc="health score of the healthy table with its usage")
        ev.data("healthy", healthy)
        ev.step(f"{good}: score {healthy['score']} (fresh {healthy['freshness_score']}, quality "
                f"{healthy['quality_score']}, reliability {healthy['reliability_score']}, usage "
                f"{healthy['usage_weight']}) flags={healthy['flags']}")
        assert healthy["score"] >= 95, healthy
        assert healthy["freshness_score"] == 100 and healthy["quality_score"] == 100

        # failures: failed writes + an open incident + a failing check pull the score down
        base = wait_until(lambda: recompute_and_get(badt, lambda b: b["score"] >= 95), timeout=60, interval=4,
                          desc="baseline score of the soon-to-fail table")
        for _ in range(2):
            bad_insert(trino, badt)
        c = api.json_ok("GET", "/api/v1/quality_checks/checks", params={"fqn": badt})["items"][0]
        api.json_ok("PUT", f"/api/v1/quality_checks/checks/{c['id']}", json={"params": {"min": 1000000}})
        assert api.json_ok("POST", f"/api/v1/quality_checks/checks/{c['id']}/run")["status"] == "fail"
        wait_until(lambda: find_incident(api, badt, "write_failed"), timeout=60, interval=3,
                   desc="write_failed incident on the unhealthy table")
        hurt = wait_until(lambda: recompute_and_get(badt, lambda b: "write_failures" in b["flags"]), timeout=60,
                          interval=4, desc="health score reflecting the failures")
        ev.step(f"{badt}: baseline {base['score']} -> after failures {hurt['score']} flags={hurt['flags']}")
        assert "open_incident" in hurt["flags"] and hurt["reliability_score"] < 100
        assert hurt["quality_score"] < base["quality_score"] and hurt["score"] < base["score"] - 20

        # a missed freshness SLA drops the score by the whole freshness weight (>= 40 points)
        sla = next(x for x in api.json_ok("GET", "/api/v1/freshness_sla/slas")["items"] if x["fqn"] == badt)
        api.json_ok("PUT", f"/api/v1/freshness_sla/slas/{sla['id']}", json={"max_age_minutes": 1})

        def breached():
            api.json_ok("POST", f"/api/v1/freshness_sla/slas/{sla['id']}/evaluate")
            return (sla_status(api, badt) or {}).get("state") == "breached"

        wait_until(breached, timeout=120, interval=5, desc="SLA on the unhealthy table to breach")
        sick = recompute_and_get(badt, lambda b: b["freshness_score"] == 0)
        assert sick, "score did not reflect the breached SLA"
        ev.step(f"{badt}: after SLA breach score {sick['score']} (freshness {sick['freshness_score']})")
        ev.data("sick", sick)
        assert base["score"] - sick["score"] >= 40, (base["score"], sick["score"])
        assert healthy["score"] - sick["score"] >= 40

        lb = api.json_ok("GET", "/api/v1/health_score/leaderboard", params={"worst": "true", "limit": 500})["items"]
        worst = [r["fqn"] for r in lb]
        assert worst.index(badt) < worst.index(good)

        # data product = usage-weighted mean of its members, with the worst member surfaced
        for p in api.json_ok("GET", "/api/v1/usage/products")["items"]:
            if p["name"] == "accept_s4_product":
                api.delete(f"/api/v1/usage/products/{p['id']}")
        prod = api.post("/api/v1/usage/products", json={"name": "accept_s4_product", "members": [good, badt]})
        assert prod.status_code == 201, prod.text
        pid = prod.json()["id"]
        res = api.json_ok("GET", f"/api/v1/health_score/products/{pid}")
        ev.data("product", res)
        members = {m["fqn"]: m for m in res["member_scores"]}
        assert set(members) == {good, badt}
        assert sick["score"] <= res["score"] <= healthy["score"], res
        assert res.get("worst_member") in (badt, None) or badt in str(res)

        # weights are live: all weight on freshness => score equals the freshness component
        api.json_ok("PUT", "/api/v1/health_score/settings", json={"freshness": 1, "quality": 0, "reliability": 0})
        only_fresh = api.json_ok("GET", f"/api/v1/health_score/tables/{badt}")
        ev.step(f"freshness-only weights: {badt} score {only_fresh['score']} (freshness {only_fresh['freshness_score']})")
        assert only_fresh["score"] == pytest.approx(only_fresh["freshness_score"])
        assert only_fresh["score"] != sick["score"]
    finally:
        api.put("/api/v1/health_score/settings", json=weights)
