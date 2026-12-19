from __future__ import annotations

import pytest

from console_api.testing.db import app_client

FEATS = ["jobs", "schedules", "freshness", "lineage", "incidents", "managed_mv", "dags", "mv_groups"]
pytestmark = pytest.mark.pg_features(*FEATS)


async def test_feature_loads_and_serves(pg_db) -> None:  # noqa: ANN001
    async with app_client(FEATS, db=pg_db, user="admin", run_migrations=False) as c:
        feats = {f["id"]: f for f in (await c.get("/api/v1/features")).json()}
        assert feats["mv_groups"]["status"] == "ok", feats["mv_groups"]["error"]
        r = await c.get("/api/v1/mv_groups/groups")
        assert r.status_code == 200 and r.json() == {"items": [], "total": 0}
