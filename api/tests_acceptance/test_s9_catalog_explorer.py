"""S9.catalog_explorer: schema browser for the 1000+ object shared catalog (tags, owner, usage, heat, paging).

Needs the stack up with `scripts/seed/shared_catalog.py` already run (tc.sh seed --demo): the seed tags objects
certified / tier / contains_pii and owners, and dataset_heat has rolled up the usage backfill.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.acceptance
P = "/api/v1/catalog_explorer"


def _biggest_schema(api) -> tuple[str, str, int]:
    best = ("iceberg", "", 0)
    for s in api.json_ok("GET", f"{P}/tree", params={"catalog": "iceberg"})["schemas"]:
        if s == "information_schema":
            continue
        n = api.json_ok("GET", f"{P}/tree", params={"catalog": "iceberg", "schema": s, "limit": 1})["total"]
        if n > best[2]:
            best = ("iceberg", s, n)
    assert best[2] > 0, "no iceberg schema with tables"
    return best


def test_objects_list_has_tags_owner_usage_and_pages(api, evidence):
    ev = evidence("S3.6", "S2.4")
    c, s, n = _biggest_schema(api)
    ev.data("schema", {"fqn": f"{c}.{s}", "objects": n})
    page = api.json_ok("GET", f"{P}/objects", params={"catalog": c, "schema": s, "limit": 25})
    assert page["all"] == n and page["total"] == n and len(page["items"]) == min(25, n)
    assert {"owner", "certified", "tier", "pii", "reads_30d", "heat", "last_updated", "health"} <= set(page["items"][0])
    ev.data("facets", page["facets"])
    ev.data("sources", page["sources"])
    if n > 25:
        nxt = api.json_ok("GET", f"{P}/objects", params={"catalog": c, "schema": s, "limit": 25, "offset": 25})
        assert {r["name"] for r in nxt["items"]}.isdisjoint({r["name"] for r in page["items"]})


def test_filters_and_sort(api, evidence):
    ev = evidence("S3.6")
    c, s, _ = _biggest_schema(api)
    allp = api.json_ok("GET", f"{P}/objects", params={"catalog": c, "schema": s, "limit": 1})
    if allp["facets"]["certified"]:
        cert = api.json_ok("GET", f"{P}/objects", params={"catalog": c, "schema": s, "certified": "true", "limit": 1000})
        assert cert["total"] == allp["facets"]["certified"] and all(r["certified"] for r in cert["items"])
    if allp["sources"].get("dataset_heat"):
        top = api.json_ok("GET", f"{P}/objects", params={"catalog": c, "schema": s, "sort": "reads_30d", "order": "desc", "limit": 50})
        reads = [r["reads_30d"] for r in top["items"]]
        ev.data("top_reads", reads[:5])
        assert reads == sorted(reads, reverse=True)
    assert api.get(f"{P}/objects", params={"catalog": c, "schema": s, "sort": "nope"}).status_code == 400


def test_tree_lazy_paging_and_table_meta(api, evidence):
    ev = evidence("S3.6")
    c, s, n = _biggest_schema(api)
    t = api.json_ok("GET", f"{P}/tree", params={"catalog": c, "schema": s, "limit": 10, "meta": "true"})
    assert t["total"] == n and len(t["tables"]) == min(10, n)
    name = t["tables"][0]["name"]
    d = api.json_ok("GET", f"{P}/table/{c}/{s}/{name}")
    ev.data("meta", d["meta"])
    assert d["meta"] is not None and "certified" in d["meta"] and "owner" in d["meta"]
