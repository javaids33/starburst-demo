# ruff: noqa: E501
"""API denials, from the real record the core request middleware keeps in `core_access_events` (core/reqlog.py).

A denied request is a 401, a 403 (require_admin, a workflow_rbac or team authz refusal) or a 422 from the workflow_rbac
write guard. This module folds those rows into `platform_metrics_api` (hour, status, user) by id watermark, skipping test
users, so the counts survive restarts and can be rebuilt from scratch (`reset`). Follow-up successes stay in the core
table; `xplane` reads them to tell whether a denied user retried and then succeeded."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from . import testdata

STATE_KEY = "api_events_last_id"
BATCH = 5000
TABLE_SQL = "SELECT id, ts, user_name, status FROM core_access_events WHERE denied AND id > %s ORDER BY id LIMIT %s"


def aggregate(rows: list[dict[str, Any]]) -> dict[tuple[datetime, int, str], int]:
    out: dict[tuple[datetime, int, str], int] = defaultdict(int)
    for r in rows:
        user = (r.get("user_name") or "-").lower()
        if testdata.is_test_user(user):
            continue
        ts = r["ts"] if r["ts"].tzinfo else r["ts"].replace(tzinfo=UTC)
        out[(ts.astimezone(UTC).replace(minute=0, second=0, microsecond=0), int(r["status"]), user)] += 1
    return dict(out)


async def flush(db: Any) -> int:
    """Fold new denial rows into the rollup. Returns how many denials were counted (test users excluded)."""
    total = 0
    while True:
        last = int(await db.fetchval("SELECT value FROM platform_metrics_state WHERE key = %s", STATE_KEY) or 0)
        try:
            rows = await db.fetch(TABLE_SQL, last, BATCH)
        except Exception:  # core table missing: nothing recorded yet
            return total
        if not rows:
            return total
        agg = aggregate(rows)
        async with db.transaction() as tx:
            if agg:
                await tx.executemany(
                    "INSERT INTO platform_metrics_api (hour, status, user_name, n) VALUES (%s, %s, %s, %s) "
                    "ON CONFLICT (hour, status, user_name) DO UPDATE SET n = platform_metrics_api.n + EXCLUDED.n",
                    [(*k, n) for k, n in agg.items()])
            await tx.execute("INSERT INTO platform_metrics_state (key, value) VALUES (%s, %s) "
                             "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", STATE_KEY, str(max(int(r["id"]) for r in rows)))
        total += sum(agg.values())
        if len(rows) < BATCH:
            return total


async def reset(db: Any) -> None:
    """Forget the API rollup so the next flush rebuilds it from the whole core table."""
    await db.execute("DELETE FROM platform_metrics_api")
    await db.execute("DELETE FROM platform_metrics_state WHERE key = %s", STATE_KEY)
