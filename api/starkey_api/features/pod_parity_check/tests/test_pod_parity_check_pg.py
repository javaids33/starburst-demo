"""Real-Postgres test (skipped unless STARKEY_TEST_DATABASE_URL is set): jsonb round trip and ordering."""

from __future__ import annotations

import pytest

from starkey_api.features.pod_parity_check.service import PodParityService
from starkey_api.testing.db import make_ctx

pytestmark = pytest.mark.pg_features("pod_parity_check")


async def test_runs_roundtrip(pg_db):
    for ok, diffs in [(True, "[]"), (False, '[{"metric": "count", "column": null, "trino": 2, "pod": 3}]')]:
        await pg_db.execute(
            "INSERT INTO pod_parity_check_runs (pod_id, table_name, snapshot_id, ok, diffs, error) "
            "VALUES ('p1', 's.t', 5, %s, %s::jsonb, NULL)", ok, diffs,
        )
    items = await PodParityService(make_ctx(db=pg_db)).runs("p1", "s.t")
    assert [i["ok"] for i in items] == [False, True]
    assert items[0]["diffs"][0]["metric"] == "count" and items[0]["table"] == "s.t"
