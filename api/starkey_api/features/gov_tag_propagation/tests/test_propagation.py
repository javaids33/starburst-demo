"""Walk unit tests plus reconcile behaviour on a real Postgres schema (pg tests skip without a DB URL)."""

from __future__ import annotations

import pytest

from starkey_api.features.gov_tag_propagation.propagate import reconcile, walk
from starkey_api.features.gov_tags.service import GovTagsService
from starkey_api.testing import app_client, make_ctx

T = "iceberg.demo"


def test_walk_cycle_and_depth():
    ch = {"a": [("b", "passthrough")], "b": [("c", "cast")], "c": [("a", "passthrough"), ("d", "aggregate")],
          "d": [("e", "passthrough")]}
    exact, derived = walk("a", ch, 6)
    assert set(exact) == {"b", "c"} and exact["c"][0] == ["a", "b", "c"]
    assert set(derived) == {"d"}  # not expanded past a derived edge
    exact, _ = walk("a", ch, 1)
    assert set(exact) == {"b"}


pg = pytest.mark.pg_features("lineage", "gov_tags", "gov_tag_propagation")


async def edge(db, st, sc, dt, dc, tr):
    await db.execute(
        "INSERT INTO lineage_column_edges (src_table, src_col, dst_table, dst_col, transform) "
        "VALUES (%s,%s,%s,%s,%s)", st, sc, dt, dc, tr)


@pg
async def test_propagate_aggregate_removal_cycle(pg_db):
    ctx = make_ctx(db=pg_db)
    tags = GovTagsService(ctx)
    await edge(pg_db, f"{T}.t", "name", f"{T}.view", "n", "passthrough")
    await edge(pg_db, f"{T}.view", "n", f"{T}.view2", "n2", "cast")
    await edge(pg_db, f"{T}.view2", "n2", f"{T}.t", "name", "passthrough")  # cycle back to origin
    await edge(pg_db, f"{T}.t", "name", f"{T}.agg", "cnt", "aggregate")
    await edge(pg_db, f"{T}.t", "name", f"{T}.manual_t", "n", "passthrough")
    await tags.set_tag(f"{T}.manual_t.n", "sensitivity", "public", "manual", "alice")
    await tags.set_tag(f"{T}.t.name", "sensitivity", "pii", "manual", "alice")

    res = await reconcile(ctx, tags)
    assert res["propagated"] == 2
    view = {t["key"]: t for t in await tags.get_tags(f"{T}.view.n")}
    assert view["sensitivity"]["value"] == "pii" and view["sensitivity"]["source"] == "propagated"
    assert (await tags.get_tags(f"{T}.view2.n2"))[0]["source"] == "propagated"
    assert (await tags.get_tags(f"{T}.manual_t.n"))[0]["value"] == "public"  # manual never overwritten
    assert (await tags.get_tags(f"{T}.t.name"))[0]["source"] == "manual"  # cycle did not touch origin
    prov = await pg_db.fetch("SELECT * FROM gov_tag_propagation_provenance WHERE fqn = %s", f"{T}.view2.n2")
    assert prov[0]["origin_fqn"] == f"{T}.t.name" and prov[0]["path"] == [
        f"{T}.t.name", f"{T}.view.n", f"{T}.view2.n2"]
    assert not await tags.get_tags(f"{T}.agg.cnt")
    sug = await tags.list_suggestions("pending")
    assert [(s["fqn"], s["source"], s["value"]) for s in sug] == [(f"{T}.agg.cnt", "derived-review", "pii")]

    assert (await reconcile(ctx, tags))["set"] == 0  # idempotent

    await tags.delete_tag(f"{T}.t.name", "sensitivity", "alice")  # origin removed
    res = await reconcile(ctx, tags)
    assert res["removed"] == 2
    assert not await tags.get_tags(f"{T}.view.n") and not await tags.get_tags(f"{T}.view2.n2")
    assert await pg_db.fetchval("SELECT count(*) FROM gov_tag_propagation_provenance") == 0


@pg
async def test_second_origin_keeps_tag_and_api(pg_db):
    ctx = make_ctx(db=pg_db, admins="root")
    tags = GovTagsService(ctx)
    await edge(pg_db, f"{T}.a", "x", f"{T}.v", "x", "passthrough")
    await edge(pg_db, f"{T}.b", "y", f"{T}.v", "x", "cast")
    await tags.set_tag(f"{T}.a.x", "sensitivity", "restricted", "ai")
    await tags.set_tag(f"{T}.b.y", "sensitivity", "pii", "imported")
    await reconcile(ctx, tags)
    assert (await tags.get_tags(f"{T}.v.x"))[0]["value"] == "pii"
    await tags.delete_tag(f"{T}.b.y", "sensitivity")
    await reconcile(ctx, tags)
    assert (await tags.get_tags(f"{T}.v.x"))[0]["value"] == "restricted"
    async with app_client(["gov_tags", "lineage", "gov_tag_propagation"], ctx=ctx, user="root") as c:
        base = "/api/v1/gov_tag_propagation"
        r = (await c.get(f"{base}/provenance", params={"fqn": f"{T}.v.x"})).json()
        assert r["total"] == 1 and r["items"][0]["origin_fqn"] == f"{T}.a.x"
        assert (await c.get(f"{base}/settings")).json() == {"strict": False, "max_depth": 6}
        assert (await c.put(f"{base}/settings", json={"strict": True})).json()["strict"] is True
        assert (await c.post(f"{base}/run")).status_code == 200
    async with app_client(["gov_tags", "lineage", "gov_tag_propagation"], ctx=ctx, user="bob") as c:
        assert (await c.post("/api/v1/gov_tag_propagation/run")).status_code == 403
