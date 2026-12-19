"""Integration: rollup against real Postgres (query_events from core migration 010). Needs CONSOLE_TEST_DATABASE_URL."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from console_api.core import watermark
from console_api.features.connector_health import service
from console_api.testing import make_ctx

pytestmark = [pytest.mark.pg_features("connector_health"), pytest.mark.integration]

NOW = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=5)


async def add_event(db, qid, catalogs, *, state="FINISHED", error_type=None, wall_s=1.0):
    seq = await db.fetchval("SELECT nextval('query_events_completed_seq')")
    await db.execute(
        "INSERT INTO query_events (query_id, internal, state, error_type, error_code, catalog, catalogs, "
        "end_time, wall_s, completed_seq) VALUES (%s, false, %s, %s, %s, %s, %s, %s, %s, %s)",
        qid,
        state,
        error_type,
        "X" if state == "FAILED" else None,
        catalogs[0] if catalogs else None,
        list(catalogs),
        NOW,
        wall_s,
        seq,
    )


async def test_rollup_separates_user_errors_and_is_idempotent(pg_db):
    await add_event(pg_db, "q_user", ["iceberg"], state="FAILED", error_type="USER_ERROR", wall_s=2.0)
    await add_event(pg_db, "q_ext", ["iceberg", "pg"], state="FAILED", error_type="EXTERNAL", wall_s=4.0)
    await add_event(pg_db, "q_ok", ["iceberg"], wall_s=6.0)
    await add_event(pg_db, "q_sys", ["system"])
    await add_event(pg_db, "q_pg", ["pg"], wall_s=1.0)

    ctx = make_ctx(db=pg_db, trino=None)
    while await service.rollup_once(ctx, limit=2):
        pass

    ice = await pg_db.fetchrow(
        "SELECT * FROM connector_health_stats WHERE catalog = 'iceberg' AND bucket_start = %s",
        NOW,
    )
    assert (ice["queries"], ice["failures_external"], ice["failures_user"]) == (3, 1, 1)
    assert ice["p95_wall_s"] == pytest.approx(5.8, rel=1e-3)  # p95 of walls {2, 4, 6}
    pg = await pg_db.fetchrow("SELECT * FROM connector_health_stats WHERE catalog = 'pg' AND bucket_start = %s", NOW)
    assert (pg["queries"], pg["failures_external"], pg["failures_user"]) == (2, 1, 0)
    assert await pg_db.fetchval("SELECT count(*) FROM connector_health_stats WHERE catalog = 'system'") == 0

    # Replaying the whole stream must not double-count (processed ledger).
    await watermark.reset(ctx, service.CONSUMER, 0)
    while await service.rollup_once(ctx, limit=2):
        pass
    again = await pg_db.fetchrow(
        "SELECT queries, failures_external, failures_user FROM connector_health_stats "
        "WHERE catalog = 'iceberg' AND bucket_start = %s",
        NOW,
    )
    assert (again["queries"], again["failures_external"], again["failures_user"]) == (3, 1, 1)

    summary = await service.error_rate_window(pg_db, "iceberg", NOW - timedelta(minutes=1), NOW + timedelta(minutes=1))
    assert summary["queries"] == 3 and summary["external_failures"] == 1 and summary["user_failures"] == 1
    assert summary["rate"] == pytest.approx(1 / 3)
