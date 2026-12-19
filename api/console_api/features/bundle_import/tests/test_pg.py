"""SQL shapes against real Postgres (skipped without CONSOLE_TEST_DATABASE_URL)."""

import pytest

from console_api.features.bundle_export.providers import BUILTIN
from console_api.features.bundle_import import service
from console_api.testing.db import make_ctx

from .conftest import KEY, NOTIFY_FILES, FakeCatalogsAdmin, NotifyProvider, StatefulTrino, make_bundle

pytestmark = pytest.mark.pg_features("bundle_import")


async def test_plan_apply_roundtrip_on_postgres(pg_db, monkeypatch):
    monkeypatch.setenv("CONSOLE_BUNDLE_KEY", KEY)
    t = StatefulTrino()
    ctx = make_ctx(db=pg_db, trino=t, admins="admin")
    for cls in BUILTIN:
        ctx.registry.register("bundle_provider", cls.id, cls())
    ctx.registry.register("bundle_provider", "notify", NotifyProvider([]))
    ca = FakeCatalogsAdmin()
    ctx.registry.register("service", "catalogs_admin", ca)
    plan = await service.create_plan(ctx, make_bundle(NOTIFY_FILES), "admin")
    assert t.ddl_statements() == [] and plan["status"] == "planned"
    assert {i["item_id"]: i["action"] for i in plan["items"]}["notify/slack.json"] == "blocked"
    await service.store_secrets(ctx, plan["id"], {"notify.slack_url": "v"})
    out = await service.apply_plan(ctx, plan["id"], [], "skip")
    assert out["status"] == "applied" and out["counts"]["ok"] == 4
    again = await service.apply_plan(ctx, plan["id"], [], "skip")
    assert again["status"] == "applied"
    res = await service.get_results(ctx, plan["id"])
    assert len(res) == 5 and all(isinstance(r["sql"], list) for r in res)
    assert (await service.list_plans(ctx))[0]["id"] == plan["id"]
    re = await service.replan(ctx, plan["id"])
    assert {i["action"] for i in re["items"]} <= {"noop", "update"}
