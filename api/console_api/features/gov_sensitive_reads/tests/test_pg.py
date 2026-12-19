"""Real Postgres: end-to-end worker, idempotency, backfill, tool grouping (needs CONSOLE_TEST_DATABASE_URL)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from console_api.core import watermark
from console_api.features.gov_sensitive_reads.ingest import process_batch
from console_api.features.gov_tags.service import GovTagsService
from console_api.testing import app_client, make_ctx

pytestmark = pytest.mark.pg_features("gov_tags", "gov_sensitive_reads")
NOW = datetime.now(UTC)
PEOPLE = {"fqn": "iceberg.demo.people", "columns": ["id", "ssn"], "physicalInputRows": 42}
PLAIN = {"fqn": "iceberg.demo.plain", "columns": ["x"], "physicalInputRows": 5}


async def _event(db, qid, seq, inputs, *, source="trino-cli", user="alice", internal=False, age_days=0):
    import json
    await db.execute(
        "INSERT INTO query_events (query_id, state, query_type, user_name, source, client_tags, io_inputs, "
        "input_tables, end_time, completed_seq, internal) "
        "VALUES (%s,'FINISHED','SELECT',%s,%s,%s,%s::jsonb,%s,%s,%s,%s)",
        qid, user, source, [], json.dumps(inputs), [i["fqn"] for i in inputs],
        NOW - timedelta(days=age_days), seq, internal,
    )


async def test_end_to_end(pg_db):
    ctx = make_ctx(db=pg_db)
    tags = GovTagsService(ctx)
    await tags.set_tag("iceberg.demo.people.ssn", "sensitivity", "pii", "manual", "t")
    await _event(pg_db, "q1", 1, [PEOPLE, PLAIN], source="trino-cli")
    await _event(pg_db, "q2", 2, [PLAIN])  # untagged -> nothing
    await _event(pg_db, "q3", 3, [PEOPLE], source="superset", user="bob")
    await _event(pg_db, "q4", 4, [PEOPLE], internal=True)  # internal excluded
    scanned, n = await process_batch(ctx)
    assert (scanned, n) == (3, 2)
    rows = await pg_db.fetch("SELECT * FROM gov_sensitive_reads_v ORDER BY query_id")
    assert [(r["query_id"], r["user_name"], r["tool"], r["fqn"], r["column_name"], r["sensitivity"], r["rows_read"])
            for r in rows] == [
        ("q1", "alice", "trino-cli", "iceberg.demo.people", "ssn", "pii", 42),
        ("q3", "bob", "superset", "iceberg.demo.people", "ssn", "pii", 42),
    ]
    # idempotent: rewinding the watermark inserts nothing new
    await watermark.reset(ctx, "gov_sensitive_reads", 0)
    assert (await process_batch(ctx))[1] == 0
    assert await pg_db.fetchval("SELECT count(*) FROM gov_sensitive_reads_reads") == 2


async def test_backfill_finds_history_and_group_by_tool(pg_db):
    ctx = make_ctx(db=pg_db, admins="root")
    await _event(pg_db, "h1", 1, [PEOPLE], source="etl-xyz", age_days=5)
    await _event(pg_db, "h2", 2, [PEOPLE], source="mystery", age_days=40)
    async with app_client(["gov_tags", "gov_sensitive_reads"], ctx=ctx, user="root") as c:
        base = "/api/v1/gov_sensitive_reads"
        assert (await c.get(f"{base}/summary")).json()["items"] == []  # nothing tagged yet
        await GovTagsService(ctx).set_tag("iceberg.demo.people.ssn", "sensitivity", "pii", "manual", "t")
        r = await c.post(f"{base}/backfill", params={"fqn": "iceberg.demo.people", "days": 30})
        assert r.status_code == 200 and r.json()["scanned"] == 1  # h2 is outside 30 days (the tag.changed
        # handler may already have inserted h1; the insert is idempotent)
        items = (await c.get(f"{base}/summary", params={"group_by": "tool"})).json()["items"]
        assert [(i["key"], i["reads"], i["rows_read"]) for i in items] == [("other", 1, 42)]
        # adding a rule re-classifies stored reads
        rule = {"field": "source", "pattern": "etl-", "tool_name": "etl"}
        r = await c.post(f"{base}/client-rules", json=rule)
        assert r.status_code == 201
        assert (await c.get(f"{base}/summary", params={"group_by": "tool"})).json()["items"][0]["key"] == "etl"
        days = (await c.get(f"{base}/summary", params={"group_by": "day"})).json()["items"]
        assert len(days) == 1 and days[0]["reads"] == 1
        st = (await c.get(f"{base}/summary", params={"group_by": "day", "stack_by": "tool"})).json()["stacks"]
        assert [(x["stack"], x["reads"]) for x in st] == [("etl", 1)]
        reads = (await c.get(f"{base}/reads", params={"tool": "etl"})).json()
        assert reads["total"] == 1 and reads["items"][0]["query_id"] == "h1"
