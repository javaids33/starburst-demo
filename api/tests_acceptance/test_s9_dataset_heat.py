"""S9.dataset_heat: hot/stale ratings over the 1000+ object shared catalog and the safe-cleanup workflow.

Needs the stack up with `scripts/seed/shared_catalog.py` already run (tc.sh seed --demo) and the dataset_heat worker having
rolled the seeded events up (the test also calls POST /refresh as admin). The usage backfill is older than the default
30-day event retention: run the api with CONSOLE_EVENT_RETENTION_DAYS=200 so the rollup sees all of it.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

pytestmark = pytest.mark.acceptance
P = "/api/v1/dataset_heat"
RATINGS = ("hot", "warm", "cool", "cold", "dormant")


_ROLLED = {"done": False}


@pytest.fixture(autouse=True)
def rolled_up(api):
    """Roll pending query events up and refresh the inventory once per run (admin only)."""
    if not _ROLLED["done"]:
        api.json_ok("POST", f"{P}/refresh")
        _ROLLED["done"] = True


@pytest.fixture
def seeded_estate_is_old_enough(api):
    """The shared catalog's tables are physically created by the seed (CTAS), so for `write_grace_days` after a fresh seed
    every table carries a real "written recently" hard blocker and nothing is safe to drop. The seed simulates months of
    traffic, so these tests look past the creation write: the grace is set to 0 for the test and restored afterwards.
    The written_recently blocker itself is covered by the unit tests."""
    grace = api.json_ok("GET", f"{P}/config")["config"]["write_grace_days"]
    api.json_ok("PUT", f"{P}/config", json={"write_grace_days": 0})
    try:
        yield
    finally:
        api.json_ok("PUT", f"{P}/config", json={"write_grace_days": grace})


def _tags(api, fqn: str) -> dict[str, str]:
    items = api.json_ok("GET", f"/api/v1/gov_tags/objects/{fqn}/tags")["items"]
    return {t["key"]: t["value"] for t in items}


def test_overview_rates_the_whole_catalog(api, evidence):
    ev = evidence("S3.6", "S2.4")
    o = api.json_ok("GET", f"{P}/overview")
    ev.data("counts", o["counts"])
    ev.data("bytes", o["bytes"])
    assert set(o["counts"]) == set(RATINGS)
    assert o["total"] >= 1000 and sum(o["counts"].values()) == o["total"]
    assert o["counts"]["hot"] + o["counts"]["warm"] >= 5, o["counts"]
    assert o["counts"]["cold"] + o["counts"]["dormant"] >= 30, o["counts"]
    assert len(o["by_schema"]) >= 20
    assert all(len(s["cells"]) == s["total"] for s in o["by_schema"])
    assert o["top_hot"] and o["top_hot"][0]["reads_7d"] >= o["thresholds"]["hot_reads_7d"]


def test_dataset_list_filters_by_rating_schema_and_idle_days(api, evidence):
    ev = evidence("S3.6")
    hot = api.json_ok("GET", f"{P}/datasets", params={"rating": "hot", "sort": "reads_7d"})
    assert hot["total"] >= 5 and all(r["rating"] == "hot" for r in hot["items"])
    top = hot["items"][0]
    assert top["users_30d"] >= 2 and top["tools_30d"] >= 1 and top["reads_30d"] >= top["reads_7d"] > 0
    legacy = api.json_ok("GET", f"{P}/datasets", params={"q": "_legacy", "min_idle_days": 60})
    ev.data("legacy_idle_60", legacy["total"])
    assert legacy["total"] >= 40, legacy["total"]
    assert all(r["rating"] in ("cold", "dormant") for r in legacy["items"])
    stricter = api.json_ok("GET", f"{P}/datasets", params={"q": "_legacy", "min_idle_days": 5000})
    assert stricter["total"] == 0
    one_schema = api.json_ok("GET", f"{P}/datasets", params={"schema": top["schema"]})
    assert one_schema["total"] >= 1 and {r["schema"] for r in one_schema["items"]} == {top["schema"]}
    detail = api.json_ok("GET", f"{P}/datasets/{top['fqn']}")
    assert detail["series"] and detail["top_users"] and detail["top_tools"]


def test_cleanup_candidates_have_a_safety_check_and_safe_sort(api, evidence, seeded_estate_is_old_enough):
    ev = evidence("S2.4", "S4.2")
    c = api.json_ok("GET", f"{P}/cleanup", params={"idle_days": 60})
    s = c["summary"]
    ev.data("summary", s)
    assert s["candidates"] >= 40 and s["candidates"] == s["safe"] + s["blocked"]
    flags = [i["safe"] for i in c["items"]]
    assert flags == sorted(flags, reverse=True), "safe-to-delete rows must sort first"
    assert s["safe"] >= 1
    assert all(not i["blockers"] or all("kind" in b and "message" in b for b in i["blockers"]) for i in c["items"])
    only = api.json_ok("GET", f"{P}/cleanup", params={"idle_days": 60, "safe_only": True})
    assert only["total"] == s["safe"] and all(i["safe"] for i in only["items"])
    longer = api.json_ok("GET", f"{P}/cleanup", params={"idle_days": 365})
    assert longer["summary"]["candidates"] <= s["candidates"]


def test_actions_deprecate_notify_and_schedule_drop(api, evidence, seeded_estate_is_old_enough):
    ev = evidence("S7.2", "S2.4")
    safe = api.json_ok("GET", f"{P}/cleanup", params={"idle_days": 60, "safe_only": True})["items"]
    assert safe, "no safe candidates"
    pick = next((i for i in safe if i["name"].endswith("_legacy")), safe[0])
    fqn = pick["fqn"]
    ev.data("object", fqn)
    try:
        r = api.json_ok("POST", f"{P}/actions", json={"action": "deprecate", "fqns": [fqn], "note": "acceptance test"})
        assert r["results"][0]["ok"], r
        tags = _tags(api, fqn)
        assert tags["lifecycle"] == "deprecated" and tags["deprecated_reason"] == "acceptance test"

        n = api.json_ok("POST", f"{P}/actions", json={"action": "notify", "fqns": [fqn]})
        ev.data("notify", n)
        assert n["results"][0]["ok"], n

        day = (date.today() + timedelta(days=14)).isoformat()
        d = api.json_ok("POST", f"{P}/actions", json={"action": "schedule_drop", "fqns": [fqn], "planned_for": day})
        ev.data("schedule_drop", d)
        assert d["results"][0]["ok"] and d["mode"] in ("release", "tag_only")
        tags = _tags(api, fqn)
        assert tags["lifecycle"] == "scheduled_drop" and tags["drop_planned_for"] == day
        row = api.json_ok("GET", f"{P}/datasets/{fqn}")
        assert row["status"] == "scheduled_drop" and len(row["actions"]) >= 3
    finally:
        api.json_ok("POST", f"{P}/actions", json={"action": "undeprecate", "fqns": [fqn]})
    assert "lifecycle" not in _tags(api, fqn)


def test_blocked_objects_refuse_a_scheduled_drop_and_non_admins_cannot_schedule(api, evidence):
    ev = evidence("S4.2")
    items = api.json_ok("GET", f"{P}/cleanup", params={"idle_days": 30})["items"]
    blocked = next((i for i in items if not i["safe"]), None)
    if blocked is None:
        pytest.skip("no blocked candidate at 30 idle days")
    day = (date.today() + timedelta(days=7)).isoformat()
    r = api.json_ok("POST", f"{P}/actions", json={"action": "schedule_drop", "fqns": [blocked["fqn"]], "planned_for": day})
    ev.data("refused", r)
    assert r["results"][0]["ok"] is False and "blocked" in r["results"][0]["error"]
    assert "scheduled_drop" != _tags(api, blocked["fqn"]).get("lifecycle")
    denied = api.post(f"{P}/actions", user="ana.lyst",
                      json={"action": "schedule_drop", "fqns": [blocked["fqn"]], "planned_for": day})
    assert denied.status_code == 403


def test_thresholds_are_configurable(api, evidence):
    ev = evidence("S3.6")
    before = api.json_ok("GET", f"{P}/config")["config"]
    try:
        api.json_ok("PUT", f"{P}/config", json={"idle_days": 45, "hot_reads_7d": 3})
        assert api.json_ok("GET", f"{P}/cleanup")["summary"]["idle_days"] == 45
        ev.data("hot_at_3", api.json_ok("GET", f"{P}/overview")["counts"]["hot"])
        assert api.put(f"{P}/config", json={"cool_days": 200, "cold_days": 10}).status_code == 422
    finally:
        api.json_ok("PUT", f"{P}/config", json={"idle_days": before["idle_days"], "hot_reads_7d": before["hot_reads_7d"]})
    assert api.json_ok("GET", f"{P}/config")["config"]["idle_days"] == before["idle_days"]
