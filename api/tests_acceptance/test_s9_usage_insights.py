"""S9.usage_insights: "how others use this table" mined from query_events, RBAC- and k-anonymity-safe.

Needs the rebuilt api (usage_insights feature) and the shared-catalog seed with its 90-day usage backfill
(scripts/seed/shared_catalog.py). The worker mines incrementally, so the first tests wait for the backlog.
"""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "seed"))
sys.path.insert(0, str(REPO / "scripts" / "traffic"))
import shared_catalog as sc  # noqa: E402

pytestmark = pytest.mark.acceptance
BASE = "/api/v1/usage_insights"
SRC = "accept-usage-insights"


@pytest.fixture(scope="module")
def plan() -> list[sc.Obj]:
    return sc.build_catalog(7)


def insights(api, fqn: str, user: str | None = None, **params) -> dict:
    return api.json_ok("GET", f"{BASE}/tables/{fqn}/insights", params=params or None, user=user)


@pytest.fixture(scope="module")
def hot_join(api_module, plan):
    """(table, partner) of a seeded hot table that has a k-anonymous join pattern; waits for the worker backlog."""
    import time

    deadline = time.monotonic() + 420
    hot = [o for o in plan if o.role == "hot"]
    while time.monotonic() < deadline:
        for o in hot:
            ins = api_module.json_ok("GET", f"{BASE}/tables/{o.fqn}/insights")
            if ins["partners"]:
                return o.fqn, ins["partners"][0]["partner"], ins
        time.sleep(10)
    pytest.fail("no hot table produced a join pattern within 7 minutes (is the usage_insights worker running?)")


@pytest.fixture(scope="module")
def api_module():
    # module-scoped client without evidence recording, used only by the waiting fixture above
    import os

    import httpx

    API_URL = os.environ.get("CONSOLE_API_URL", "http://localhost:8700").rstrip("/")
    DEFAULT_USER = os.environ.get("CONSOLE_ACCEPTANCE_USER", "admin")

    class _A:
        def json_ok(self, method, path, **kw):
            r = httpx.request(method, API_URL + path, headers={"X-Console-User": DEFAULT_USER}, timeout=120, **kw)
            assert r.is_success, (path, r.status_code, r.text[:300])
            return r.json()

    return _A()


def test_table_insights_for_a_hot_table_show_joins_filters_columns_tools(api, hot_join, evidence):
    ev = evidence("S3.6", "S5.1")
    fqn, partner, _ = hot_join
    ins = insights(api, fqn)
    ev.data("insights", {k: ins[k] for k in ("fqn", "k", "summary", "partners", "filters", "tools")})
    assert ins["k"] == 3 and ins["restricted"] is False and ins["scope"]["admin"] is True
    assert ins["summary"]["users"] >= 3 and ins["summary"]["queries"] >= 3
    assert any(p["partner"] == partner and p["conditions"] for p in ins["partners"])
    assert ins["tools"] and ins["columns"] and ins["shapes"]
    for group in (ins["partners"], ins["filters"], ins["columns"], ins["tools"], ins["shapes"]):
        assert all(x["users"] >= 3 for x in group), group  # k-anonymity


def test_no_literals_leak_into_patterns_or_examples(api, hot_join, evidence):
    ev = evidence("S5.1")
    fqn, _, _ = hot_join
    ins = insights(api, fqn)
    shown = json.dumps([ins["filters"], [s["example"] for s in ins["shapes"]], ins["joins"]])
    ev.data("sample", shown[:600])
    assert "'" not in shown, shown[:400]
    assert "199" not in shown  # no seeded date literals such as 1996-01-01


def test_join_suggestions_for_two_tables_are_oriented_and_ranked(api, hot_join, evidence):
    ev = evidence("S5.1")
    left, right, _ = hot_join
    fwd = api.json_ok("GET", f"{BASE}/suggest/joins", params={"left": left, "right": right})
    rev = api.json_ok("GET", f"{BASE}/suggest/joins", params={"left": right, "right": left})
    ev.data("forward", fwd["items"][:3])
    assert fwd["total"] >= 1 and rev["total"] >= 1
    top = fwd["items"][0]
    assert top["left_column"] and top["right_column"] and top["users"] >= 3
    assert [i["users"] for i in fwd["items"]] == sorted((i["users"] for i in fwd["items"]), reverse=True)
    mirrored = {(i["right_column"], i["left_column"]) for i in rev["items"]}
    assert (top["left_column"], top["right_column"]) in mirrored
    bad = api.get(f"{BASE}/suggest/joins", params={"left": "orders", "right": right})
    assert bad.status_code == 422


def test_editor_completion_after_join_on_and_where(api, hot_join, evidence):
    ev = evidence("S5.1")
    left, right, ins = hot_join
    sql = f"SELECT * FROM {left} l JOIN {right} r ON "
    items = api.json_ok("POST", f"{BASE}/suggest", json={"sql": sql, "cursor": len(sql)})
    ev.data("on_items", items[:3])
    assert items and items[0]["label"].startswith("l.") and " = r." in items[0]["label"]
    assert "used by" in items[0]["detail"] and items[0]["score"] > 1000
    assert api.json_ok("POST", f"{BASE}/suggest", json={"sql": "SELECT 1", "cursor": 8}) == []
    if ins["filters"]:
        w = f"SELECT * FROM {left} WHERE "
        got = api.json_ok("POST", f"{BASE}/suggest", json={"sql": w, "cursor": len(w)})
        assert got and "used by" in got[0]["detail"]


def test_rbac_viewer_without_access_sees_nothing_and_cannot_lower_k(api, hot_join, evidence):
    ev = evidence("S5.1", "S7.1")
    fqn, partner, _ = hot_join
    outsider = insights(api, fqn, user="nobody_usage_insights")
    ev.data("outsider", {k: outsider[k] for k in ("restricted", "partners", "scope")})
    assert outsider["restricted"] is True and outsider["partners"] == [] and outsider["scope"]["admin"] is False
    assert api.json_ok("GET", f"{BASE}/suggest/joins", params={"left": fqn, "right": partner},
                       user="nobody_usage_insights")["items"] == []
    low = insights(api, fqn, user="nobody_usage_insights", min_users=1)
    assert low["k"] == 3  # only admins may lower the threshold
    assert insights(api, fqn, min_users=1)["k"] == 1


def test_reader_sees_insights_only_for_tables_they_read_and_no_foreign_names(api, hot_join, evidence):
    ev = evidence("S5.1", "S7.1")
    fqn, _, _ = hot_join
    row = api.json_ok("GET", "/api/v1/query_events", params={"tag": sc.SEED_TAG, "table": fqn, "limit": 1})["items"][0]
    reader = row.get("user_name") or row.get("user")
    ins = insights(api, fqn, user=reader)
    ev.data("reader", {"user": reader, "restricted": ins["restricted"], "scope": ins["scope"]})
    assert ins["scope"]["admin"] is False and ins["restricted"] is False
    team_users = {u for p in ins["partners"] for u in p["team_users"]} | {u for f in ins["filters"] for u in f["team_users"]}
    everyone = {u for u, _ in sc.all_users()}
    assert len(team_users) < len(everyone), "a non-admin must not see every user's name"
    for s in ins["shapes"]:
        assert "example_raw" not in s or s.get("example_user") == reader or s.get("example_user") in team_users


def test_new_usage_is_mined_incrementally_and_only_shown_at_k_users(api, trino, wait_until, evidence):
    ev = evidence("S5.1")
    left, right = "tpch.tiny.nation", "tpch.tiny.region"
    sql = (f"SELECT n.name, r.name FROM {left} n JOIN {right} r ON n.regionkey = r.regionkey "
           "WHERE n.nationkey > 3")

    def seen(**kw):
        items = api.json_ok("GET", f"{BASE}/suggest/joins", params={"left": left, "right": right, **kw})["items"]
        return next((i for i in items if i["left_column"] == "regionkey"), None)

    # Fresh users per run; other people (seeded traffic, earlier runs) may already use this join, so the
    # "hidden below k" check only applies when nobody did before this run.
    base = (seen(min_users=1) or {}).get("users", 0)
    run = uuid.uuid4().hex[:6]
    users = [f"acc_ui_{run}_a", f"acc_ui_{run}_b", f"acc_ui_{run}_c"]
    for u in users[:2]:
        trino(sql, user=u, source=SRC)
    low = wait_until(lambda: (seen(min_users=1) or {}).get("users", 0) >= base + 2 and seen(min_users=1),
                     timeout=90, interval=3, desc="2 new users of the join pattern mined (admin, k=1)")
    ev.data("two_users", {**low, "users_before": base})
    if base == 0:
        assert seen() is None, "a pattern used by 2 people must stay hidden at k=3"
    trino(sql, user=users[2], source=SRC)
    top = wait_until(lambda: seen(), timeout=90, interval=3, desc="join pattern visible once 3 people used it")
    ev.data("three_users", top)
    assert top["users"] >= 3
    # one of those three people can now see it too (RBAC: they read both tables themselves)
    mine = api.json_ok("GET", f"{BASE}/suggest/joins", params={"left": left, "right": right}, user=users[0])
    assert any(i["left_column"] == "regionkey" for i in mine["items"])
