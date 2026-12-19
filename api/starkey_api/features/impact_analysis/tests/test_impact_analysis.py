from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from starkey_api.core.db import Jsonb
from starkey_api.features.gov_tags.service import GovTagsService
from starkey_api.features.impact_analysis import service as svc
from starkey_api.features.lineage.service import LineageService
from starkey_api.testing import app_client, make_ctx

pytestmark = pytest.mark.pg_features("lineage", "gov_tags", "impact_analysis")

T, V1, V2 = "iceberg.demo.t", "iceberg.demo.v1", "iceberg.demo.v2"


def test_match_fields_and_regex():
    c = {"match_client_tag": "tableau", "match_source": None, "match_user": "^svc_"}
    assert svc.match_fields(c, "svc_bi", "x", ["Tableau-Server"]) == ["match_user", "match_client_tag"]
    assert svc.match_fields(c, "alice", "x", ["tableau"]) == []
    assert svc.match_fields({}, "a", "b", ["c"]) == []
    assert svc.clamp_depth(99) == 10 and svc.clamp_depth(0) == 1 and svc.clamp_depth("x") == 5
    with pytest.raises(ValueError):
        svc.validate_regex("(")


async def seed(db):
    now = datetime.now(UTC)
    for n, k in ((T, "table"), (V1, "view"), (V2, "view")):
        await db.execute("INSERT INTO lineage_nodes (id, kind) VALUES (%s, %s)", n, k)
    for s, d in ((T, V1), (V1, V2)):
        await db.execute(
            "INSERT INTO lineage_edges (src, dst, edge_type, run_count) VALUES (%s, %s, 'view', 1)", s, d)
    return now


async def read(db, qid, table, *, user="u", source=None, tags=(), ago_days=0.0, internal=False):
    seq = await db.fetchval("SELECT nextval('query_events_completed_seq')")
    await db.execute(
        "INSERT INTO query_events (query_id, internal, state, user_name, source, client_tags, tables, input_tables, "
        "io_inputs, end_time, completed_seq) VALUES (%s, %s, 'FINISHED', %s, %s, %s, %s, %s, %s, %s, %s)",
        qid, internal, user, source, list(tags), [table], [table], Jsonb([]),
        datetime.now(UTC) - timedelta(days=ago_days), seq)


def make(db, **kw):
    ctx = make_ctx(db=db, **kw)
    ctx.registry.register("service", "lineage", LineageService(ctx))
    ctx.registry.register("service", "gov_tags", GovTagsService(ctx))
    return ctx


async def test_impact_chain_owners_consumers_report(pg_db):
    await seed(pg_db)
    await pg_db.execute("INSERT INTO gov_tags_contacts (fqn, owner, team) VALUES ('iceberg.demo', 'alice', 'data')")
    await pg_db.execute("INSERT INTO gov_tags_contacts (fqn, owner) VALUES (%s, 'bob')", V2)
    await read(pg_db, "r1", V2, source="tableau-server", tags=["tableau"])
    await read(pg_db, "r2", V1, source="tableau-server", tags=["tableau"], ago_days=10)
    await read(pg_db, "r3", V1, source="superset", tags=["sset"])
    await read(pg_db, "r4", V1, source="starkey-lineage", tags=["crawl"], internal=True)
    await read(pg_db, "r5", V1, source="old", tags=["old"], ago_days=45)
    ctx = make(pg_db)
    async with app_client(["lineage", "impact_analysis"], ctx=ctx) as c:
        r = await c.post("/api/v1/impact_analysis/consumers",
                         json={"name": "Sales board", "kind": "dashboard", "match_client_tag": "^tableau$",
                               "owner": "carol", "audience_scope": "org", "audience_size": 50})
        assert r.status_code == 201
        r = await c.get(f"/api/v1/impact_analysis/{T}", params={"depth": 5})
        assert r.status_code == 200
        body = r.json()
        assert body["root"] == T
        assert [(n["fqn"], n["distance"]) for n in body["downstream"]] == [(V1, 1), (V2, 2)]
        v1, v2 = body["downstream"]
        assert (v1["owner"], v1["team"]) == ("alice", "data") and v2["owner"] == "bob"
        assert v1["queries_7d"] == 1 and v1["last_read"]  # r2 (10d) and r5 (45d) outside the 7d window
        assert v2["queries_7d"] == 1
        assert body["owners"] == ["alice", "bob", "carol"]
        by = {x["name"]: x for x in body["consumers"]}
        assert by["Sales board"]["discovered"] is False and by["Sales board"]["matched_by"] == ["match_client_tag"]
        assert by["superset/sset"]["discovered"] is True
        assert "starkey-lineage/crawl" not in by and "old/old" not in by
        # depth=1
        d1 = (await c.get(f"/api/v1/impact_analysis/{T}?depth=1")).json()
        assert [n["fqn"] for n in d1["downstream"]] == [V1]
        # unknown 404
        assert (await c.get("/api/v1/impact_analysis/iceberg.x.nothing")).status_code == 404
        # report
        rep = await c.post(f"/api/v1/impact_analysis/report/{T}")
        assert rep.status_code == 200 and rep.headers["content-type"].startswith("text/markdown")
        assert V1 in rep.text and V2 in rep.text and "Sales board" in rep.text
    s = ctx.registry.service("impact_analysis")
    assert s is not None
    assert (await s.match_consumer("x", "y", ["tableau"]))["name"] == "Sales board"
    assert await s.match_consumer("x", "y", ["other"]) is None
    assert (await s.impact(T, 99))["root"] == T


async def test_consumer_crud(pg_db):
    ctx = make(pg_db, admins="root")
    async with app_client(["lineage", "impact_analysis"], ctx=ctx) as c:
        base = "/api/v1/impact_analysis/consumers"
        assert (await c.post(base, json={"name": "x"})).status_code == 422  # no matcher
        assert (await c.post(base, json={"name": "x", "match_user": "("})).status_code == 422
        r = await c.post(base, json={"name": "x", "kind": "app", "match_source": "^app$"})
        cid = r.json()["id"]
        assert (await c.post(base, json={"name": "x", "match_source": "a"})).status_code == 409
        assert (await c.put(f"{base}/{cid}", json={"name": "x2", "match_source": "b"})).json()["name"] == "x2"
        lst = (await c.get(base)).json()
        assert lst["total"] == 1 and (await c.get(base + "/")).status_code == 200
        assert (await c.delete(f"{base}/{cid}")).status_code == 403
        assert (await c.delete(f"{base}/{cid}", headers={"X-Starkey-User": "root"})).status_code == 200
        assert (await c.get(f"{base}/{cid}")).status_code == 404
