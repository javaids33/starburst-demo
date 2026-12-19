"""Real-Postgres test (skipped unless STARKEY_TEST_DATABASE_URL is set): history ordering and current()."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from starkey_api.features.pod_freshness.service import PodFreshnessService, prune
from starkey_api.testing.db import make_ctx

pytestmark = pytest.mark.pg_features("pod_freshness")

T0 = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)


async def test_history_ordered_current_latest_and_prune(pg_db):
    svc = PodFreshnessService(make_ctx(db=pg_db))
    for i, (st, lag) in enumerate([("fresh", 0), ("lagging", 1), ("stale", 3)]):
        await pg_db.execute(
            "INSERT INTO pod_freshness_samples VALUES (%s, 's', 't', 9, 8, %s, %s, %s, %s)",
            "p1", lag, float(i), st, T0 + timedelta(seconds=30 * (2 - i)),  # inserted newest-first
        )
    await pg_db.execute(
        "INSERT INTO pod_freshness_samples VALUES ('p1', 's', 'old', 1, 1, 0, 0, 'fresh', now() - interval '8 days')"
    )
    hist = await svc.history("p1", "t")
    assert [h["sampled_at"] for h in hist] == sorted(h["sampled_at"] for h in hist)
    cur = await svc.current("p1")
    assert {c["table"]: c["state"] for c in cur}["t"] == "fresh"  # i=0 has the newest sampled_at
    assert await prune(pg_db) == 1
    assert (await pg_db.fetchval("SELECT lagging_s FROM pod_freshness_settings")) == 60
