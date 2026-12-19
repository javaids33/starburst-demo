"""S9.usage: table usage by client tool / team, grouped top, and idle-ordered unused list."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.acceptance
BASE = "/api/v1/usage"


def test_top_grouped_by_tool_and_team(api):
    for g in ("tool", "team", "source"):
        r = api.json_ok("GET", f"{BASE}/tables/top", params={"group_by": g, "since": "90d"})
        assert r["group_by"] == g
        assert all({"group", "queries", "users"} <= set(i) for i in r["items"])
    assert api.json_ok("GET", f"{BASE}/tables/top", params={"group_by": "table"})["items"] is not None


def test_table_usage_has_tool_breakdown(api):
    top = api.json_ok("GET", f"{BASE}/tables/top", params={"since": "90d", "limit": 1})["items"]
    if not top:
        pytest.skip("no usage recorded")
    u = api.json_ok("GET", f"{BASE}/tables/{top[0]['fqn']}/usage")
    assert {"by_source", "by_tool", "by_team"} <= set(u)
    tools = [t["tool"] for t in u["by_tool"]]
    assert all(t == t.lower() for t in tools)


def test_unused_longest_idle_first(api):
    items = api.json_ok("GET", f"{BASE}/unused", params={"days": 30, "limit": 500})["items"]
    ages = [i["days_unused"] for i in items if i["days_unused"] is not None]
    assert ages == sorted(ages, reverse=True)
    seen_never = False
    for i in items:
        if i["days_unused"] is None:
            seen_never = True
        else:
            assert not seen_never, "never-read tables must come last"
