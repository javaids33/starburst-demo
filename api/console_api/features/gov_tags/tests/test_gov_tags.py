from __future__ import annotations

import pytest

from console_api.features.gov_tags.contract import GOLDEN_INHERITANCE
from console_api.features.gov_tags.service import (
    GovTagsService,
    InvalidFqn,
    ancestors,
    canonical_fqn,
    level_of,
    resolve_effective,
)
from console_api.testing import FakeDb, app_client, make_ctx


@pytest.mark.parametrize("case", GOLDEN_INHERITANCE, ids=lambda c: c["name"])
def test_golden_inheritance(case):
    assert resolve_effective(case["fqn"], case["contacts"], case["defaults"]) == case["expected"]


def test_fqn_helpers():
    assert canonical_fqn("Iceberg.Demo.T") == "iceberg.demo.t"
    assert ancestors("a.b.c") == ["a.b.c", "a.b", "a"]
    assert level_of("a") == "catalog" and level_of("a.b.c.d") == "column"
    for bad in ("", "a..b", "a.b.c.d.e", 'a."b'):
        with pytest.raises(InvalidFqn):
            canonical_fqn(bad)


async def test_invalid_fqn_is_422():
    async with app_client(["gov_tags"], db=FakeDb(), user="alice") as c:
        assert (await c.get("/api/v1/gov_tags/objects/a..b/tags")).status_code == 422
        assert (await c.put("/api/v1/gov_tags/objects/a.b.c.d.e/contacts", json={"owner": "x"})).status_code == 422
        assert (await c.get("/api/v1/gov_tags/history", params={"fqn": "a..b"})).status_code == 422


async def test_bad_sensitivity_422():
    async with app_client(["gov_tags"], db=FakeDb(), user="alice") as c:
        r = await c.put("/api/v1/gov_tags/objects/a.b.c/tags", json={"key": "sensitivity", "value": "secret"})
        assert r.status_code == 422


async def test_service_registered():
    async with app_client(["gov_tags"], db=FakeDb()) as c:
        assert isinstance(c.ctx.registry.service("gov_tags"), GovTagsService)


async def test_settings_default_used():
    ctx = make_ctx(db=FakeDb())
    ctx.settings = ctx.settings.model_copy()
    object.__setattr__(ctx.settings, "default_owner", "platform")
    out = await GovTagsService(ctx).effective_contacts("c.s.t")
    assert out == {"owner": {"value": "platform", "inherited_from": "settings"}}


async def test_derive_contact_suggestions_from_owner_and_siblings():
    rows = [
        {"fqn": "c.s.a", "owner": "alice", "team": "data-eng", "oncall": None, "support_channel": "#help"},
        {"fqn": "c.s.b", "owner": "alice", "team": None, "oncall": None, "support_channel": None},
        {"fqn": "c.s.c", "owner": None, "team": "data-eng", "oncall": None, "support_channel": "#help"},
        {"fqn": "c.s.d", "owner": None, "team": None, "oncall": None, "support_channel": None},
    ]
    db = FakeDb().when("FROM gov_tags_contacts WHERE fqn LIKE", rows)
    svc = GovTagsService(make_ctx(db=db))
    seen: list[tuple] = []

    async def fake_add(fqn, field, value, source, confidence=None, rationale=None):
        seen.append((fqn, field, value, confidence))
        return len(seen)

    svc.add_suggestion = fake_add  # type: ignore[method-assign]
    out = await svc.derive_contact_suggestions("C.S")
    assert out["created"] == len(seen)
    assert ("c.s.b", "contact.team", "data-eng", 0.8) in seen  # same owner
    assert ("c.s.d", "contact.team", "data-eng", 0.6) in seen  # schema majority
    assert ("c.s.d", "contact.support_channel", "#help", 0.6) in seen
    assert not any(f == "contact.oncall" for _, f, _, _ in seen)
    with pytest.raises(ValueError):
        await svc.derive_contact_suggestions("c")


async def test_suggestion_filters_and_bulk():
    db = FakeDb().when("FROM gov_tags_suggestions WHERE", [])
    async with app_client(["gov_tags"], db=db, user="alice") as c:
        r = await c.get(
            "/api/v1/gov_tags/suggestions",
            params={"status": "pending", "schema": "Iceberg.Demo", "field": "contact.owner", "min_confidence": 0.5},
        )
        assert r.status_code == 200
        args = db.calls("FROM gov_tags_suggestions WHERE")[-1][1]
        assert "iceberg.demo.%" in args and 0.5 in args
        assert (await c.get("/api/v1/gov_tags/suggestions", params={"min_confidence": 2})).status_code == 422
        r = await c.post("/api/v1/gov_tags/suggestions/bulk", json={"ids": [1, 2], "verb": "reject"})
        assert r.status_code == 200 and r.json()["missing"] == [1, 2]
        assert (await c.post("/api/v1/gov_tags/suggestions/bulk", json={"ids": [1], "verb": "nuke"})).status_code == 422
        assert (await c.post("/api/v1/gov_tags/suggestions/derive", params={"schema": "iceberg"})).status_code == 422
