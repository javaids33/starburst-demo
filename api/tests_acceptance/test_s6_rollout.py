"""S6.2 Live config rollout with automatic rollback.

Catalog config is changed on a running Trino (dynamic catalogs, no restart): catalogs_admin versions every change,
catalog_rollout validates the new config on a `<name>__canary` catalog, promotes it, watches connector health and
rolls back to the previous version automatically on errors. Objects are prefixed accept_s6_.
Note: ALTER CATALOG SET PROPERTIES does not exist in Trino 484, so promotion is DROP+CREATE with rollback.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

PG_URL = "jdbc:postgresql://postgres:5432/console"
PG = {"connection-url": PG_URL, "connection-user": "console", "connection-password": "console"}
# non-secret properties: catalogs_admin updates replace the whole non-secret set (secrets are kept when omitted)
BASE = {"connection-url": PG_URL, "connection-user": "console"}
TERMINAL = {"succeeded", "rolled_back", "failed", "aborted"}


def _drop(api, name: str) -> None:
    api.delete(f"/api/v1/catalogs_admin/catalogs/{name}", params={"confirm": name})


def _live_catalogs(trino) -> set[str]:
    return {r[0] for r in trino("SHOW CATALOGS")["rows"]}


def _mk_pg(api, name: str, **extra) -> dict:
    _drop(api, name)
    return api.json_ok("POST", "/api/v1/catalogs_admin/catalogs",
                       json={"name": name, "connector": "postgresql", "properties": {**PG, **extra},
                             "note": "acceptance S6.2"})


@pytest.fixture
def pg_catalog(api):
    created: list[str] = []

    def make(name: str, **extra):
        created.append(name)
        return _mk_pg(api, name, **extra)

    yield make
    for n in created:
        _drop(api, n)


def _wait_terminal(api, wait_until, run_id: int, timeout: float = 150):
    return wait_until(
        lambda: (lambda r: r if r["state"] in TERMINAL else None)(
            api.json_ok("GET", f"/api/v1/catalog_rollout/rollouts/{run_id}")),
        timeout=timeout, interval=2, desc=f"rollout {run_id} to reach a terminal state")


def test_catalog_lifecycle_without_restart(api, trino, evidence):
    """catalogs_admin: create, change, disable/enable, version history and rollback on the live Trino."""
    ev = evidence("S6.2")
    name = "accept_s6_life"
    _drop(api, name)
    created = api.json_ok("POST", "/api/v1/catalogs_admin/catalogs",
                          json={"name": name, "connector": "tpch", "properties": {"tpch.splits-per-node": 4}})
    ev.step(f"created {name} v{created['current_version']}")
    assert name in _live_catalogs(trino)  # visible to Trino immediately, no restart
    assert int(trino(f"SELECT count(*) FROM {name}.tiny.nation")["rows"][0][0]) == 25
    try:
        upd = api.json_ok("PUT", f"/api/v1/catalogs_admin/catalogs/{name}",
                          json={"properties": {"tpch.splits-per-node": 2}, "note": "S6.2 change"})
        assert upd["current_version"] == 2 and str(upd["properties"]["tpch.splits-per-node"]) == "2"
        assert int(trino(f"SELECT count(*) FROM {name}.tiny.nation")["rows"][0][0]) == 25
        vers = api.json_ok("GET", f"/api/v1/catalogs_admin/catalogs/{name}/versions")["items"]
        assert [v["version"] for v in sorted(vers, key=lambda v: v["version"])] == [1, 2]

        dis = api.json_ok("POST", f"/api/v1/catalogs_admin/catalogs/{name}/disable")
        assert dis["desired_state"] == "disabled" and name not in _live_catalogs(trino)
        ev.step("disabled: gone from SHOW CATALOGS")
        api.json_ok("POST", f"/api/v1/catalogs_admin/catalogs/{name}/enable")
        assert name in _live_catalogs(trino)

        rb = api.json_ok("POST", f"/api/v1/catalogs_admin/catalogs/{name}/rollback/1")
        assert str(rb["properties"]["tpch.splits-per-node"]) == "4" and rb["current_version"] == 3
        hist = api.json_ok("GET", f"/api/v1/catalogs_admin/catalogs/{name}/history")["items"]
        actions = [h["action"] for h in hist]
        ev.data("history_actions", actions)
        assert {"create", "update", "disable", "enable", "rollback"} <= set(actions)

        # a broken change is refused and the previous version stays live
        bad = api.put(f"/api/v1/catalogs_admin/catalogs/{name}", json={"properties": {"tpch.bogus-property": "x"}})
        ev.step(f"invalid property -> {bad.status_code}")
        assert bad.status_code == 400
        assert api.json_ok("GET", f"/api/v1/catalogs_admin/catalogs/{name}")["current_version"] == 3
        assert int(trino(f"SELECT count(*) FROM {name}.tiny.nation")["rows"][0][0]) == 25
    finally:
        _drop(api, name)
    assert name not in _live_catalogs(trino)


def test_valid_rollout_succeeds_and_canary_is_cleaned_up(api, trino, wait_until, evidence):
    ev = evidence("S6.2")
    name = "accept_s6_okroll"
    _drop(api, name)
    api.json_ok("POST", "/api/v1/catalogs_admin/catalogs",
                json={"name": name, "connector": "tpch", "properties": {"tpch.splits-per-node": 4}})
    try:
        run = api.json_ok("POST", "/api/v1/catalog_rollout/rollouts", json={
            "catalog": name, "properties": {"tpch.splits-per-node": 2}, "note": "acceptance S6.2",
            "policy": {"probe_sql": ["SELECT count(*) FROM {catalog}.tiny.nation"], "probe_interval_s": 2,
                       "watch_minutes": 0.15, "min_samples": 3}})
        ev.step(f"rollout {run['id']} created in state {run['state']}, from v{run['from_version']}")
        seen_canary = []

        def poll():
            r = api.json_ok("GET", f"/api/v1/catalog_rollout/rollouts/{run['id']}")
            if f"{name}__canary" in _live_catalogs(trino):
                seen_canary.append(r["state"])
            return r if r["state"] in TERMINAL else None

        done = wait_until(poll, timeout=150, interval=1, desc="rollout to finish")
        ev.data("rollout", done)
        assert done["state"] == "succeeded", done
        assert done["to_version"] == done["from_version"] + 1
        phases = {c["phase"] for c in done["checks"]}
        assert {"canary", "promoting", "watching"} <= phases and all(c["ok"] for c in done["checks"])
        cat = api.json_ok("GET", f"/api/v1/catalogs_admin/catalogs/{name}")
        assert cat["current_version"] == done["to_version"]
        assert str(cat["properties"]["tpch.splits-per-node"]) == "2"
        assert f"{name}__canary" not in _live_catalogs(trino)
        assert int(trino(f"SELECT count(*) FROM {name}.tiny.nation")["rows"][0][0]) == 25
        ev.step(f"succeeded; live catalog now v{cat['current_version']}; canary seen while in states {seen_canary}")

        # connector health knows about the catalog and its probe
        probe = api.json_ok("POST", f"/api/v1/connector_health/catalogs/{name}/probe")
        assert probe["ok"] is True, probe
    finally:
        _drop(api, name)


def test_failing_canary_never_touches_live_catalog(api, trino, wait_until, pg_catalog, evidence):
    ev = evidence("S6.2")
    name = "accept_s6_badcanary"
    before = pg_catalog(name)
    run = api.json_ok("POST", "/api/v1/catalog_rollout/rollouts", json={
        "catalog": name, "properties": {"connection-url": "jdbc:postgresql://postgres:5432/accept_no_such_db"},
        "policy": {"probe_sql": ["SHOW SCHEMAS FROM {catalog}"], "probe_interval_s": 2, "watch_minutes": 0.1}})
    done = _wait_terminal(api, wait_until, run["id"])
    ev.data("rollout", done)
    ev.step(f"state={done['state']} reason={done['reason']}")
    assert done["state"] == "failed" and "canary" in (done["reason"] or "")
    cat = api.json_ok("GET", f"/api/v1/catalogs_admin/catalogs/{name}")
    assert cat["current_version"] == before["current_version"] == done["from_version"]
    assert cat["properties"]["connection-url"] == PG_URL
    assert f"{name}__canary" not in _live_catalogs(trino)
    # live catalog kept serving
    assert int(trino(f"SELECT count(*) FROM {name}.console_public.console_freshness")["rows"][0][0]) >= 0


def _error_burst_rollout(api, trino, wait_until, pg_catalog, ev, name: str, next_minute: bool) -> None:
    before = pg_catalog(name)
    run = api.json_ok("POST", "/api/v1/catalog_rollout/rollouts", json={
        "catalog": name, "properties": {**BASE, "case-insensitive-name-matching": "true"},
        "policy": {"probe_sql": ["SHOW SCHEMAS FROM {catalog}"], "probe_interval_s": 2, "watch_minutes": 5,
                   "min_samples": 3, "max_error_rate": 0.05}})
    ev.step(f"rollout {run['id']} from v{run['from_version']}")

    def reached_watching():
        r = api.json_ok("GET", f"/api/v1/catalog_rollout/rollouts/{run['id']}")
        assert r["state"] not in TERMINAL, f"rollout ended early: {r['state']} {r['reason']}"
        return r if r["state"] == "watching" else None

    watching = wait_until(reached_watching, timeout=90, interval=1, desc="rollout to reach watching")
    promoted = watching["to_version"]
    cur = api.json_ok("GET", f"/api/v1/catalogs_admin/catalogs/{name}")
    assert cur["current_version"] == promoted
    assert cur["properties"].get("case-insensitive-name-matching") in ("true", True)
    if next_minute:  # connector_health buckets are per minute; move past the promotion minute
        started = datetime.fromisoformat(watching["phase_started_at"].replace("Z", "+00:00")).replace(second=0)
        wait_until(lambda: datetime.now(UTC).replace(second=0, microsecond=0) > started, timeout=90, interval=1,
                   desc="the next wall-clock minute")

    # inject real connector failures (remote database error -> EXTERNAL)
    fails = []
    for _ in range(8):
        r = trino(f"SELECT * FROM TABLE({name}.system.query(query => 'select 1/0'))", check=False)
        assert r["state"] == "FAILED" and r["error"]["error_type"] == "EXTERNAL", r
        fails.append(r["query_id"])
    ev.data("injected_failed_queries", fails)

    def rolled_back():
        r = api.json_ok("GET", f"/api/v1/catalog_rollout/rollouts/{run['id']}")
        return r if r["state"] in TERMINAL else None

    done = wait_until(rolled_back, timeout=75, interval=2, desc="automatic rollback after the error burst")
    ev.data("rollout", done)
    ev.step(f"state={done['state']} reason={done['reason']}")
    assert done["state"] == "rolled_back", done
    assert "error rate" in done["reason"]
    cat = api.json_ok("GET", f"/api/v1/catalogs_admin/catalogs/{name}")
    # a new version is created whose properties equal the pre-rollout version
    assert cat["current_version"] > promoted
    assert "case-insensitive-name-matching" not in cat["properties"]
    assert cat["properties"]["connection-url"] == before["properties"]["connection-url"]
    hist = api.json_ok("GET", f"/api/v1/catalogs_admin/catalogs/{name}/history")["items"]
    assert any(h["action"] == "rollback" and h["actor"] == "catalog_rollout" for h in hist), hist[:5]
    assert int(trino(f"SELECT count(*) FROM {name}.console_public.console_freshness")["rows"][0][0]) >= 0

    inc = api.json_ok("GET", "/api/v1/incidents", params={"limit": 200})
    items = inc.get("items", inc) if isinstance(inc, dict) else inc
    mine = [i for i in items if i.get("fqn") == name and "rollout" in (i.get("title") or "")]
    ev.data("incidents", mine)
    assert mine, "no 'catalog rollout rolled back' incident was opened"


def test_error_burst_right_after_promotion_rolls_back_automatically(api, trino, wait_until, pg_catalog, evidence):
    """Errors that start immediately after promotion (same minute) must trigger the automatic rollback."""
    _error_burst_rollout(api, trino, wait_until, pg_catalog, evidence("S6.2"), "accept_s6_autorb", next_minute=False)


def test_error_burst_in_a_later_minute_rolls_back_automatically(api, trino, wait_until, pg_catalog, evidence):
    _error_burst_rollout(api, trino, wait_until, pg_catalog, evidence("S6.2"), "accept_s6_autorb2",
                         next_minute=True)


def test_user_errors_do_not_trigger_rollback(api, trino, wait_until, pg_catalog, evidence):
    ev = evidence("S6.2")
    name = "accept_s6_usererr"
    pg_catalog(name)
    run = api.json_ok("POST", "/api/v1/catalog_rollout/rollouts", json={
        "catalog": name, "properties": {**BASE, "case-insensitive-name-matching": "true"},
        "policy": {"probe_sql": ["SHOW SCHEMAS FROM {catalog}"], "probe_interval_s": 2, "watch_minutes": 0.5,
                   "min_samples": 3, "max_error_rate": 0.05}})
    wait_until(lambda: api.json_ok("GET", f"/api/v1/catalog_rollout/rollouts/{run['id']}")["state"]
               in ("watching", "succeeded"), timeout=90, interval=1, desc="watching")
    for i in range(8):  # USER_ERROR: table does not exist
        r = trino(f"SELECT * FROM {name}.console_public.accept_s6_missing_{i}", check=False)
        assert r["state"] == "FAILED" and r["error"]["error_type"] == "USER_ERROR"
    done = _wait_terminal(api, wait_until, run["id"], timeout=150)
    ev.step(f"state={done['state']} reason={done['reason']}")
    assert done["state"] == "succeeded", done


def test_manual_rollback_and_abort(api, trino, wait_until, pg_catalog, evidence):
    ev = evidence("S6.2")
    name = "accept_s6_manual"
    pg_catalog(name)
    run = api.json_ok("POST", "/api/v1/catalog_rollout/rollouts", json={
        "catalog": name, "properties": {**BASE, "case-insensitive-name-matching": "true"},
        "policy": {"probe_sql": ["SHOW SCHEMAS FROM {catalog}"], "probe_interval_s": 2, "watch_minutes": 10}})
    # a second rollout on the same catalog is refused while one is active
    dup = api.post("/api/v1/catalog_rollout/rollouts", json={"catalog": name, "properties": {}})
    assert dup.status_code == 409, dup.text
    wait_until(lambda: api.json_ok("GET", f"/api/v1/catalog_rollout/rollouts/{run['id']}")["state"] == "watching",
               timeout=90, interval=1, desc="watching")
    rb = api.json_ok("POST", f"/api/v1/catalog_rollout/rollouts/{run['id']}/rollback")
    ev.step(f"manual rollback -> {rb['state']}: {rb['reason']}")
    assert rb["state"] == "rolled_back"
    cat = api.json_ok("GET", f"/api/v1/catalogs_admin/catalogs/{name}")
    assert "case-insensitive-name-matching" not in cat["properties"]
    assert api.post(f"/api/v1/catalog_rollout/rollouts/{run['id']}/abort").status_code == 409
    # non-admin cannot start rollouts
    assert api.post("/api/v1/catalog_rollout/rollouts", json={"catalog": name}, user="accept_s6_nobody"
                    ).status_code in (401, 403)


def test_partial_property_rollout_succeeds(api, trino, wait_until, pg_catalog, evidence):
    """A rollout that only names the property being changed must keep the catalog's other properties.

    The canary is built from current + new properties, so the operator reasonably expects promotion to do the same.
    """
    ev = evidence("S6.2")
    name = "accept_s6_partial"
    pg_catalog(name)
    run = api.json_ok("POST", "/api/v1/catalog_rollout/rollouts", json={
        "catalog": name, "properties": {"case-insensitive-name-matching": "true"},
        "policy": {"probe_sql": ["SHOW SCHEMAS FROM {catalog}"], "probe_interval_s": 2, "watch_minutes": 0.1}})
    done = _wait_terminal(api, wait_until, run["id"])
    ev.data("rollout", done)
    ev.step(f"state={done['state']} reason={(done['reason'] or '')[:200]}")
    assert done["state"] == "succeeded", done["reason"]
    cat = api.json_ok("GET", f"/api/v1/catalogs_admin/catalogs/{name}")
    assert cat["properties"]["connection-url"] == PG_URL
    assert cat["properties"]["case-insensitive-name-matching"] in ("true", True)
