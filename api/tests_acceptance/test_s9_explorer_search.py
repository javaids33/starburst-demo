"""S9.explorer_search: type filter, tag:/owner:/team:/domain: tokens and offset paging over the shared catalog."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.acceptance
P = "/api/v1/explorer_search/"


def test_types_filter_returns_only_tables(api):
    body = api.json_ok("GET", P, params={"q": "customer", "types": "table", "limit": 50})
    assert body["items"] and {i["object_type"] for i in body["items"]} == {"table"}


def test_offset_pages_do_not_overlap(api):
    a = api.json_ok("GET", P, params={"q": "customer", "limit": 5})
    b = api.json_ok("GET", P, params={"q": "customer", "limit": 5, "offset": 5})
    assert b["offset"] == 5 and a["total"] == b["total"]
    keys = lambda r: {(i["fqn"], i["column_name"]) for i in r["items"]}  # noqa: E731
    assert not keys(a) & keys(b)


def test_tag_token_reads_gov_tags(api):
    body = api.json_ok("GET", P, params={"q": "tag:contains_pii", "limit": 100})
    for item in body["items"]:
        tags = api.json_ok("GET", f"/api/v1/gov_tags/objects/{item['fqn']}/tags")["items"]
        assert any("contains_pii" in (t["key"], t["value"]) for t in tags), item["fqn"]


def test_unknown_owner_matches_nothing(api):
    body = api.json_ok("GET", P, params={"q": "customer owner:nobody-here-xyz"})
    assert body["total"] == 0
