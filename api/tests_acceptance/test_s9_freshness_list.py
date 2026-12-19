"""S9.freshness: the list is paged, can be sorted most-overdue-first and carries owner/team."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.acceptance
P = "/api/v1/freshness"


def test_paged_overdue_first(api, evidence):
    ev = evidence("S3.6")
    full = api.json_ok("GET", P, params={"sort": "overdue", "limit": 50})
    ev.data("total", full["total"])
    assert full["limit"] == 50 and len(full["items"]) <= 50
    ages = [i["age_minutes"] for i in full["items"] if i["age_minutes"] is not None]
    assert ages == sorted(ages, reverse=True)
    if full["total"] > 50:
        nxt = api.json_ok("GET", P, params={"sort": "overdue", "limit": 50, "offset": 50})
        assert nxt["total"] == full["total"]
        assert {i["fqn"] for i in nxt["items"]}.isdisjoint({i["fqn"] for i in full["items"]})
    assert all("owner" in i and "team" in i for i in full["items"])


def test_team_filter(api):
    teams = api.json_ok("GET", f"{P}/teams")["items"]
    if not teams:
        pytest.skip("no teams in gov_tags")
    j = api.json_ok("GET", P, params={"team": teams[0], "limit": 100})
    assert all((i["team"] or "").lower() == teams[0].lower() for i in j["items"])
