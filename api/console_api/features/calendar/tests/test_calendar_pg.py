"""Calendar against real Postgres (skipped without CONSOLE_TEST_DATABASE_URL)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from console_api.testing import app_client

pytestmark = pytest.mark.pg_features("schedules", "calendar")


async def test_detected_and_occurrences(pg_db):
    now = datetime.now(UTC).replace(minute=7, second=0, microsecond=0)
    for i in range(8):
        await pg_db.execute(
            "INSERT INTO query_events (query_id, user_name, source, sql, fingerprint, state, create_time, end_time, "
            "internal) "
            "VALUES (%s, 'alice', 'cron', 'select 1', 'fp-h', 'FINISHED', %s, %s, false)",
            f"q{i}", now - timedelta(hours=i), now - timedelta(hours=i),
        )
    await pg_db.execute(
        "INSERT INTO schedules_schedules (name, target_type, target_id, cron, timezone, enabled) "
        "VALUES ('h', 'job', '1', '0 * * * *', 'UTC', true)")
    async with app_client(["schedules", "calendar"], db=pg_db, user="alice", run_migrations=False) as c:
        r = await c.get("/api/v1/calendar/detected")
        assert r.status_code == 200, r.text
        assert [d["fingerprint"] for d in r.json()["items"]] == ["fp-h"]
        r = await c.get("/api/v1/calendar/occurrences", params={
            "from": "2031-01-01T00:00:00Z", "to": "2031-01-02T00:00:00Z"})
        assert r.json()["total"] == 24
        await c.post("/api/v1/calendar/detected/fp-h/adopt", json={})
        assert (await c.get("/api/v1/calendar/detected")).json()["total"] == 0
