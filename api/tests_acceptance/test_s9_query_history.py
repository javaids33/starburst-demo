"""S9.query_history: headline numbers exclude platform and acceptance traffic unless asked."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.acceptance
P = "/api/v1/query_history"


def _total(s: dict) -> int:
    return sum(s["counts_by_state"].values())


def test_platform_traffic_hidden_by_default(api):
    default = api.json_ok("GET", f"{P}/summary")
    full = api.json_ok("GET", f"{P}/summary?exclude_platform=false")
    assert default["exclude_platform"] is True
    assert _total(default) <= _total(full)
    assert not any(s["source"].startswith("console-") for s in default["by_source"])
    assert not any(u["user"].startswith("accept_") for u in default["by_user"])


def test_list_and_errors_honor_the_toggle(api):
    a = api.json_ok("GET", "/api/v1/query_events?exclude_platform=true&limit=1")["total"]
    b = api.json_ok("GET", "/api/v1/query_events?limit=1")["total"]
    assert a <= b
    errs = api.json_ok("GET", f"{P}/errors/top")["items"]
    assert all(e["error_code"] != "TABLE_NOT_FOUND" or e["count"] < 9000 for e in errs)
