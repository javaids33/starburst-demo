from __future__ import annotations

import pytest

from starkey_api.features.gov_tags.contract import GOLDEN_INHERITANCE
from starkey_api.features.gov_tags.service import (
    GovTagsService,
    InvalidFqn,
    ancestors,
    canonical_fqn,
    level_of,
    resolve_effective,
)
from starkey_api.testing import FakeDb, app_client, make_ctx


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
