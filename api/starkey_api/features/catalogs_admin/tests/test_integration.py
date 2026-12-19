"""Live Trino (dynamic catalogs) + Postgres. Creates and drops catalog scratch_catalogs_admin."""

import os

import pytest

from starkey_api.core.trino import TrinoClient
from starkey_api.features.catalogs_admin.service import CatalogError, CatalogsAdminService
from starkey_api.testing.db import make_ctx

NAME = "scratch_catalogs_admin"


@pytest.mark.integration
@pytest.mark.pg_features("catalogs_admin")
async def test_live_create_bad_edit_rolls_back(pg_db):
    trino = TrinoClient(os.environ.get("STARKEY_TEST_TRINO_URL", "http://localhost:8080"))
    svc = CatalogsAdminService(make_ctx(db=pg_db, trino=trino))
    try:
        await svc.create(NAME, "tpch", {}, "admin")
        res = await trino.execute("SHOW CATALOGS")
        assert NAME in [r[0] for r in res.rows]
        with pytest.raises(CatalogError) as ei:
            await svc.update(NAME, {"tpch.splits-per-node": "not-a-number"}, "admin")
        assert ei.value.extra["outcome"] == "rolled_back"
        res = await trino.execute(f"SELECT count(*) FROM {NAME}.tiny.nation")
        assert res.rows[0][0] == 25
        assert (await svc.history(NAME))[0]["outcome"] == "rolled_back"
    finally:
        await trino.execute(f"DROP CATALOG IF EXISTS {NAME}")
        await trino.aclose()
