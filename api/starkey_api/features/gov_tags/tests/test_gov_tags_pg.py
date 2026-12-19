"""Behaviour against real Postgres (skipped without STARKEY_TEST_DATABASE_URL)."""

from __future__ import annotations

import pytest

from starkey_api.features.gov_tags.contract import GOLDEN_INHERITANCE
from starkey_api.features.gov_tags.service import GovTagsService
from starkey_api.testing import app_client, make_ctx

pytestmark = pytest.mark.pg_features("gov_tags")


async def test_golden_cases_via_db(pg_db):
    for case in GOLDEN_INHERITANCE:
        ctx = make_ctx(db=pg_db)
        for f, v in case["defaults"].items():
            object.__setattr__(ctx.settings, f"default_{f}", v)
        svc = GovTagsService(ctx)
        await pg_db.execute("DELETE FROM gov_tags_contacts")
        for fqn, fields in case["contacts"].items():
            await svc.set_contacts(fqn, fields, "manual", "t")
        assert await svc.effective_contacts(case["fqn"]) == case["expected"], case["name"]


async def test_inheritance_override_history_api(pg_db):
    async with app_client(["gov_tags"], ctx=make_ctx(db=pg_db), user="alice") as c:
        base = "/api/v1/gov_tags/objects"
        assert (
            await c.put(f"{base}/iceberg.demo/contacts", json={"owner": "alice", "team": "data"})
        ).status_code == 200
        eff = (await c.get(f"{base}/iceberg.demo.t/effective")).json()["contacts"]
        assert eff["owner"] == {"value": "alice", "inherited_from": "iceberg.demo"}
        await c.put(f"{base}/iceberg.demo.t/contacts", json={"owner": "bob"})
        eff = (await c.get(f"{base}/iceberg.demo.t/effective")).json()["contacts"]
        assert eff["owner"] == {"value": "bob", "inherited_from": "iceberg.demo.t"}
        assert eff["team"]["inherited_from"] == "iceberg.demo"
        # clearing an override falls back
        await c.put(f"{base}/iceberg.demo.t/contacts", json={"owner": None})
        eff = (await c.get(f"{base}/iceberg.demo.t/effective")).json()["contacts"]
        assert eff["owner"]["inherited_from"] == "iceberg.demo"
        hist = (await c.get("/api/v1/gov_tags/history", params={"fqn": "iceberg.demo.t"})).json()["items"]
        assert [h["key"] for h in hist] == ["contact.owner", "contact.owner"]
        assert hist[0]["new_value"] is None and hist[0]["old_value"] == "bob" and hist[0]["actor"] == "alice"
        events = c.ctx.bus.published("tag.changed")
        assert {"fqn": "iceberg.demo.t", "key": "contact.owner"} in events


async def test_manual_not_overwritten_and_suggestions(pg_db):
    ctx = make_ctx(db=pg_db)
    svc = GovTagsService(ctx)
    assert await svc.set_tag("c.s.t.col", "sensitivity", "pii", "manual", "alice") is True
    assert await svc.set_tag("c.s.t.col", "sensitivity", "public", "ai", "bot") is False
    assert (await svc.get_tags("c.s.t.col"))[0]["value"] == "pii"
    assert await svc.set_tag("c.s.t.col", "sensitivity", "restricted", "manual", "alice") is True
    # non-manual can be overwritten by non-manual
    assert await svc.set_tag("c.s.t", "domain", "sales", "inferred", "bot") is True
    assert await svc.set_tag("c.s.t", "domain", "finance", "ai", "bot") is True
    # sensitive view
    rows = await pg_db.fetch(f"SELECT column_name, sensitivity FROM {pg_db.public_schema}.gov_tags_sensitive_columns")
    assert rows == [{"column_name": "col", "sensitivity": "restricted"}]
    await svc.set_tag("c.s.t", "sensitivity", "pii", "manual", "a")
    rows = await pg_db.fetch(f"SELECT column_name FROM {pg_db.public_schema}.gov_tags_sensitive_columns ORDER BY 1")
    assert [r["column_name"] for r in rows] == ["*", "col"]
    eff = await pg_db.fetchrow(
        f"SELECT sensitivity FROM {pg_db.public_schema}.gov_tags_effective_v WHERE fqn = 'c.s.t.col'"
    )
    assert eff["sensitivity"] == "restricted"

    sid = await svc.add_suggestion("c.s.t", "domain", "ops", "ai", 0.7, "because")
    assert sid
    assert await svc.add_suggestion("c.s.t", "domain", "ops", "ai") is None  # duplicate pending
    r = await svc.reject_suggestion(sid, "alice")
    assert r["status"] == "rejected"
    assert await svc.add_suggestion("c.s.t", "domain", "ops", "ai") is None  # rejected < 30 days
    await pg_db.execute("UPDATE gov_tags_suggestions SET decided_at = now() - interval '31 days'")
    sid2 = await svc.add_suggestion("c.s.t", "domain", "ops", "ai")
    assert sid2 and sid2 != sid
    acc = await svc.accept_suggestion(sid2, "alice")
    assert acc["status"] == "accepted" and acc["applied"] is True
    tags = {t["key"]: t for t in await svc.get_tags("c.s.t")}
    assert tags["domain"]["value"] == "ops" and tags["domain"]["source"] == "ai"
    # contact suggestion; manual tag blocks accept
    sid3 = await svc.add_suggestion("c.s.t.col", "sensitivity", "public", "inferred")
    assert (await svc.accept_suggestion(sid3, "alice"))["applied"] is False
    sid4 = await svc.add_suggestion("c.s", "contact.owner", "carol", "inferred")
    assert (await svc.accept_suggestion(sid4, "alice"))["applied"] is True
    assert (await svc.effective_contacts("c.s.t"))["owner"] == {"value": "carol", "inherited_from": "c.s"}
    assert await svc.count_team_refs("data") == 0


async def test_suggestion_endpoints(pg_db):
    svc = GovTagsService(make_ctx(db=pg_db))
    sid = await svc.add_suggestion("c.s.t", "tier", "gold", "ai", 0.9, "r")
    async with app_client(["gov_tags"], ctx=make_ctx(db=pg_db), user="alice") as c:
        r = await c.get("/api/v1/gov_tags/suggestions", params={"status": "pending"})
        assert r.json()["total"] == 1
        r = await c.post(f"/api/v1/gov_tags/suggestions/{sid}/accept")
        assert r.status_code == 200 and r.json()["status"] == "accepted"
        assert (await c.post("/api/v1/gov_tags/suggestions/9999/reject")).status_code == 404
        r = await c.get("/api/v1/gov_tags/tags", params={"key": "tier", "value": "gold"})
        assert r.json()["items"][0]["fqn"] == "c.s.t"
        r = await c.request("DELETE", "/api/v1/gov_tags/objects/c.s.t/tags", params={"key": "tier"})
        assert r.status_code == 200
