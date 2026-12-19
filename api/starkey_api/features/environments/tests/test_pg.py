"""Environments registry against real Postgres (pg_db: throwaway schema, dropped afterwards).

Run with STARKEY_TEST_DATABASE_URL=postgresql://starkey:starkey@localhost:5433/starkey; skipped otherwise.
"""

import pytest

from starkey_api.core.settings import Settings
from starkey_api.features.environments.service import EnvConflict, EnvironmentsService, seed_local
from starkey_api.testing.db import make_ctx


@pytest.mark.pg_features("environments")
async def test_crud_seed_and_url_lookup(pg_db):
    ctx = make_ctx(db=pg_db, settings=Settings(env="dev"))
    await seed_local(ctx)
    svc = EnvironmentsService(ctx)

    local = await svc.current()
    assert local["name"] == "dev" and local["is_local"] is True

    uat = await svc.create(
        {
            "name": "uat",
            "kind": "uat",
            "trino_url": "https://trino.uat.example.com",
            "api_url": None,
            "token_env": "STARKEY_UAT_TOKEN",
            "air_gapped": False,
            "color": "#3b82f6",
        }
    )
    assert uat["kind"] == "uat" and uat["token_env"] == "STARKEY_UAT_TOKEN"
    with pytest.raises(EnvConflict):
        await svc.create({"name": "uat", "kind": "uat", "trino_url": "https://x"})

    assert await svc.trino_url("uat") == "https://trino.uat.example.com"
    assert await svc.trino_url("ghost") is None

    upd = await svc.update("uat", {"trino_url": "https://trino2.uat.example.com", "air_gapped": True})
    assert upd["trino_url"] == "https://trino2.uat.example.com" and upd["air_gapped"] is True
    assert [r["name"] for r in await svc.list()] == ["dev", "uat"]

    res = await svc.ping("uat")
    assert res["ok"] is False and "air-gapped" in res["error"]

    await svc.delete("uat")
    assert await svc.get("uat") is None
    with pytest.raises(EnvConflict):
        await svc.delete("dev")


@pytest.mark.pg_features("environments")
async def test_only_one_local_environment(pg_db):
    await seed_local(make_ctx(db=pg_db, settings=Settings(env="dev")))
    await seed_local(make_ctx(db=pg_db, settings=Settings(env="prod")))
    rows = await pg_db.fetch("SELECT name FROM environments_envs WHERE is_local ORDER BY name")
    assert [r["name"] for r in rows] == ["prod"]
