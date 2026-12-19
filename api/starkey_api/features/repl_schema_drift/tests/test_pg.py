"""Real-Postgres check of the migration, policy upsert and event JSON (skipped without STARKEY_TEST_DATABASE_URL)."""

from __future__ import annotations

import pytest

from starkey_api.features.repl_schema_drift import service
from starkey_api.testing.db import make_ctx
from starkey_api.testing.trino import FakeTrino

pytestmark = pytest.mark.pg_features("repl_jobs", "repl_schema_drift")


async def test_events_and_policy_roundtrip(pg_db) -> None:  # type: ignore[no-untyped-def]
    t = FakeTrino()
    t.when(r"src_pg\".information_schema\.columns", ["c", "t"], [["id", "integer"], ["email", "varchar"]])
    t.when(r"iceberg\".information_schema\.columns", ["c", "t"], [["id", "integer"]])
    ctx = make_ctx(db=pg_db, trino=t, admins="admin")
    jid = await pg_db.fetchval(
        "INSERT INTO repl_jobs_jobs (name, source_catalog, src_schema, src_table, target_schema, target_table, mode) "
        "VALUES ('d','src_pg','public','o','scratch_d','o','full') RETURNING id")
    assert (await service.get_policy(ctx, jid))["on_add"] == "auto"
    assert (await service.put_policy(ctx, jid, {"on_drop": "pause"}))["on_drop"] == "pause"
    assert (await service.check(ctx, jid))["status"] == "evolved"
    rows, total = await service.list_events(ctx, jid, 10, 0)
    assert total == 1 and rows[0]["change"]["diff"]["added"][0]["column"] == "email"
    assert rows[0]["change"]["before"] == [{"column": "id", "type": "integer"}]
