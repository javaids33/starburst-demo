"""S7.2 Contacts that drive alerts: failure and freshness alerts (sections 2 and 4) are routed using the gov_tags
contacts (owner / team / oncall / support_channel) of the affected object.

Alert delivery goes to the always-on webhook-sink (container webhook-sink:8099, host localhost:8099).
"""

from __future__ import annotations

import time

import httpx
import pytest

CAT, S1, S2 = "iceberg", "accept_s7_alerts", "accept_s7_alerts2"
SINK_HOST = "http://localhost:8099"
SINK_IN = "http://webhook-sink:8099/hook"
TEAM_A, TEAM_B = "accept_s7_a", "accept_s7_b"
HOOK_A, HOOK_B = "accept_s7_a_hook", "accept_s7_b_hook"
CONTACTS = ("owner", "team", "oncall", "support_channel")


def _sink(channel: str) -> list[dict]:
    try:
        return httpx.get(f"{SINK_HOST}/messages", params={"channel": channel}, timeout=5).json()["items"]
    except (httpx.HTTPError, ValueError, KeyError):
        pytest.skip("webhook-sink not reachable on localhost:8099")


def _sink_for(channel: str, fqn: str) -> list[dict]:
    return [m for m in _sink(channel) if (m.get("body") or {}).get("fqn") == fqn]


def _setup_team(api, team: str, hook: str, sink_channel: str) -> int:
    existing = {t["name"] for t in api.json_ok("GET", "/api/v1/teams")["items"]}
    if team not in existing:
        api.json_ok("POST", "/api/v1/teams", json={"name": team})
    chans = {c["name"]: c for c in api.json_ok("GET", "/api/v1/notify/channels")["items"]}
    if hook not in chans:
        return api.json_ok("POST", "/api/v1/notify/channels", json={
            "name": hook, "type": "webhook", "team": team, "config": {"url": f"{SINK_IN}/{sink_channel}"}})["id"]
    return chans[hook]["id"]


def _reset_routes(api, marker: str) -> None:
    for r in api.json_ok("GET", "/api/v1/notify/routes")["items"]:
        m = r["match"] or {}
        if str(m.get("fqn_prefix", "")).startswith(marker) or m.get("tag_value") == "accept_s7":
            api.delete(f"/api/v1/notify/routes/{r['id']}")


def _contacts(api, fqn: str, **vals) -> None:
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{fqn}/contacts", json={**{k: None for k in CONTACTS}, **vals})


def _table(trino, schema: str, name: str) -> str:
    trino(f"CREATE SCHEMA IF NOT EXISTS {CAT}.{schema}")
    trino(f"CREATE TABLE IF NOT EXISTS {CAT}.{schema}.{name} (id bigint, v bigint)")
    return f"{CAT}.{schema}.{name}"


def _resolve_open(api, fqn: str) -> None:
    for i in api.json_ok("GET", "/api/v1/incidents", params={"fqn": fqn, "status": "active"})["items"]:
        api.post(f"/api/v1/incidents/{i['id']}/resolve")


@pytest.fixture
def alert_env(api, trino):
    _setup_team(api, TEAM_A, HOOK_A, TEAM_A)
    _setup_team(api, TEAM_B, HOOK_B, TEAM_B)
    _reset_routes(api, f"{CAT}.accept_s7_alerts")
    yield
    _reset_routes(api, f"{CAT}.accept_s7_alerts")


def test_failed_write_alert_goes_to_the_team_in_the_object_contacts(api, trino, wait_until, evidence, alert_env):
    ev = evidence("S7.2")
    t_a, t_b = _table(trino, S1, "t_a"), _table(trino, S1, "t_b")
    for f in (f"{CAT}.{S1}", t_a, t_b):
        _contacts(api, f)
    ev.step("schema contact team=A inherited by t_a; t_b overrides team=B")
    _contacts(api, f"{CAT}.{S1}", team=TEAM_A, owner="accept_s7_nobody")
    _contacts(api, t_b, team=TEAM_B)
    api.json_ok("POST", "/api/v1/notify/routes", json={
        "priority": 1, "match": {"fqn_prefix": f"{CAT}.{S1}"}, "target": "team", "throttle_minutes": 0})
    for t in (t_a, t_b):
        _resolve_open(api, t)

    ev.step("simulate shows the ordered trace and chosen channel for each table")
    sa = api.json_ok("POST", "/api/v1/notify/simulate", json={"fqn": t_a, "kind": "write_failed"})
    sb = api.json_ok("POST", "/api/v1/notify/simulate", json={"fqn": t_b, "kind": "write_failed"})
    ev.data("trace_a", sa)
    ev.data("trace_b", sb)
    assert HOOK_A in {d["channel"] for d in sa["deliveries"]} and HOOK_B not in {d["channel"] for d in sa["deliveries"]}
    assert HOOK_B in {d["channel"] for d in sb["deliveries"]} and HOOK_A not in {d["channel"] for d in sb["deliveries"]}
    assert sa["contacts"]["team"] == TEAM_A and sb["contacts"]["team"] == TEAM_B

    ev.step("cause real failed writes (division by zero) from a non-adhoc source")
    base = {a: len(_sink_for(h, f)) for a, h, f in (("a", TEAM_A, t_a), ("b", TEAM_B, t_b))}
    for t in (t_a, t_b):
        r = trino(f"INSERT INTO {t} SELECT 1, 1/0", source="accept-s7-job", check=False)
        assert r["state"] == "FAILED", r

    got_a = wait_until(lambda: _sink_for(TEAM_A, t_a)[base["a"]:], timeout=120, interval=3,
                       desc="team A webhook receives the write_failed alert for t_a")
    got_b = wait_until(lambda: _sink_for(TEAM_B, t_b)[base["b"]:], timeout=120, interval=3,
                       desc="team B webhook receives the write_failed alert for t_b")
    ev.data("sink_a", got_a[0]["body"])
    ev.data("sink_b", got_b[0]["body"])
    assert got_a[0]["body"]["kind"] == "write_failed" and got_a[0]["body"]["fqn"] == t_a
    assert got_b[0]["body"]["kind"] == "write_failed" and got_b[0]["body"]["fqn"] == t_b
    time.sleep(3)
    assert not _sink_for(TEAM_B, t_a), "alert for t_a leaked to team B"
    assert not _sink_for(TEAM_A, t_b), "alert for t_b leaked to team A"
    for t in (t_a, t_b):
        _resolve_open(api, t)


def test_freshness_sla_breach_alert_follows_contacts(api, trino, wait_until, evidence, alert_env):
    ev = evidence("S7.2")
    t = _table(trino, S1, "t_fresh")
    for f in (f"{CAT}.{S1}", t):
        _contacts(api, f)
    _contacts(api, t, team=TEAM_B)
    api.json_ok("POST", "/api/v1/notify/routes", json={
        "priority": 1, "match": {"fqn_prefix": f"{CAT}.{S1}"}, "target": "team", "throttle_minutes": 0})
    _resolve_open(api, t)
    trino(f"INSERT INTO {t} VALUES (1, 1)", user="accept_s7_writer")
    base = len(_sink_for(TEAM_B, t))

    slas = {s["fqn"]: s for s in api.json_ok("GET", "/api/v1/freshness_sla/slas")["items"]}
    if t in slas:
        api.delete(f"/api/v1/freshness_sla/slas/{slas[t]['id']}")
    sla = api.json_ok("POST", "/api/v1/freshness_sla/slas", json={
        "fqn": t, "kind": "max_age", "max_age_minutes": 1, "grace_minutes": 0})
    ev.data("sla", sla)

    def breached():
        api.post(f"/api/v1/freshness_sla/slas/{sla['id']}/evaluate")
        return _sink_for(TEAM_B, t)[base:]

    got = wait_until(breached, timeout=180, interval=10, desc="SLA breach alert at team B (the table's team)")
    ev.data("sink_message", got[0]["body"])
    assert got[0]["body"]["fqn"] == t and got[0]["body"]["kind"] in ("sla_breach", "freshness_sla")
    assert not _sink_for(TEAM_A, t)
    api.delete(f"/api/v1/freshness_sla/slas/{sla['id']}")
    _resolve_open(api, t)


def test_owner_oncall_and_support_channel_targets(api, trino, wait_until, evidence, alert_env):
    ev = evidence("S7.2")
    t_owner, t_sup = _table(trino, S2, "t_owner"), _table(trino, S2, "t_support")
    for f in (f"{CAT}.{S2}", t_owner, t_sup):
        _contacts(api, f)
    owner = "accept_s7_owner"
    ev.step("route 'owner' for the schema; a tag-driven route sends tagged objects to their support_channel contact")
    api.json_ok("POST", "/api/v1/notify/routes", json={
        "priority": 2, "match": {"fqn_prefix": f"{CAT}.{S2}"}, "target": "owner", "throttle_minutes": 0})
    api.json_ok("POST", "/api/v1/notify/routes", json={
        "priority": 1, "match": {"fqn_prefix": f"{CAT}.{S2}", "tag_key": "accept_s7_route", "tag_value": "accept_s7"},
        "target": "support_channel", "throttle_minutes": 0})
    _contacts(api, t_owner, owner=owner, team=TEAM_A)
    _contacts(api, t_sup, owner=owner, team=TEAM_A, support_channel=HOOK_B)
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{t_sup}/tags", json={"key": "accept_s7_route", "value": "accept_s7"})
    for t in (t_owner, t_sup):
        _resolve_open(api, t)

    tr = api.json_ok("POST", "/api/v1/notify/simulate", json={"fqn": t_owner, "kind": "refresh_failed"})
    ev.data("trace_owner", tr)
    chans = [d["channel"] or f"inbox:{d['recipient']}" for d in tr["deliveries"]]
    assert f"inbox:{owner}" in chans and HOOK_A in chans, chans
    tr2 = api.json_ok("POST", "/api/v1/notify/simulate", json={"fqn": t_sup, "kind": "refresh_failed"})
    ev.data("trace_support", tr2)
    assert [d["channel"] for d in tr2["deliveries"]] == [HOOK_B], tr2["deliveries"]

    base_a, base_b = len(_sink_for(TEAM_A, t_owner)), len(_sink_for(TEAM_B, t_sup))
    for t in (t_owner, t_sup):
        api.json_ok("POST", "/api/v1/incidents/simulate", json={"kind": "refresh_failed", "fqn": t, "severity": "critical"})
    wait_until(lambda: _sink_for(TEAM_A, t_owner)[base_a:], timeout=60, interval=2,
               desc="owner-route alert reaches the owner's team channel")
    wait_until(lambda: _sink_for(TEAM_B, t_sup)[base_b:], timeout=60, interval=2,
               desc="tag-route alert reaches the support_channel contact")
    time.sleep(2)
    assert not _sink_for(TEAM_A, t_sup), "support_channel route must win over the owner/team route"

    ev.step("owner receives the alert in their in-app inbox")
    inbox = wait_until(
        lambda: [i for i in api.json_ok("GET", "/api/v1/notify/inbox", user=owner)["items"]
                 if t_owner in (i.get("body", "") + i.get("title", "") + str(i.get("link") or ""))
                 or "refresh_failed" in str(i)], timeout=30, interval=2, desc="owner inbox item")
    ev.data("inbox_item", inbox[0])
    assert api.json_ok("GET", "/api/v1/notify/inbox/count", user=owner)["unread"] >= 1
    for t in (t_owner, t_sup):
        _resolve_open(api, t)


def test_oncall_fallback_when_no_route_matches(api, trino, evidence, alert_env):
    ev = evidence("S7.2")
    t = _table(trino, S2, "t_oncall")
    _contacts(api, t)
    _contacts(api, t, oncall="accept_s7_pager")
    _reset_routes(api, f"{CAT}.accept_s7_alerts")
    ev.step("with no matching route and only an oncall contact, the fallback chain reaches the oncall inbox")
    api.json_ok("POST", "/api/v1/notify/routes", json={
        "priority": 1, "match": {"fqn_prefix": f"{CAT}.{S2}", "kinds": ["accept_s7_never"]}, "target": "team"})
    tr = api.json_ok("POST", "/api/v1/notify/simulate", json={"fqn": t, "kind": "write_failed"})
    ev.data("trace", tr)
    assert any(d["recipient"] == "accept_s7_pager" for d in tr["deliveries"]), tr
    assert any(s.get("step") == "target" and s.get("target") == "oncall" for s in tr["steps"])
