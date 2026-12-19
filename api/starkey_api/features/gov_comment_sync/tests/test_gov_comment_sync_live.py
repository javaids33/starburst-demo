"""Live test against the shared Trino + Postgres (skipped without STARKEY_TEST_DATABASE_URL / STARKEY_TEST_TRINO_URL).

Uses a scratch Iceberg schema iceberg.scratch_gov_comment_sync which is dropped afterwards.
"""

from __future__ import annotations

import os

import pytest

from starkey_api.core import comments
from starkey_api.core.trino import TrinoClient
from starkey_api.features.gov_comment_sync.service import CommentSync
from starkey_api.features.gov_tags.service import GovTagsService
from starkey_api.testing import make_ctx

pytestmark = [pytest.mark.integration, pytest.mark.pg_features("gov_tags", "gov_comment_sync")]

SCHEMA = "scratch_gov_comment_sync"
T = f"iceberg.{SCHEMA}.t"


async def test_live_roundtrip(pg_db):
    url = os.environ.get("STARKEY_TEST_TRINO_URL")
    if not url:
        pytest.skip("STARKEY_TEST_TRINO_URL not set")
    trino = TrinoClient(url)
    ctx = make_ctx(db=pg_db, trino=trino)
    ctx.registry.register("service", "gov_tags", GovTagsService(ctx))
    run = lambda sql: trino.execute_checked(sql, source="starkey-test")  # noqa: E731
    try:
        await run(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
        await run(f"CREATE TABLE {T} (a bigint COMMENT 'col a') COMMENT 'human text'")
        await run(f"COMMENT ON TABLE {T} IS "
                  + "'human text [starkey:{\"last_refreshed\":\"2026-01-01T00:00:00Z\",\"team\":\"ext-team\"}]'")
        svc = CommentSync(ctx)
        await svc.set_enabled(T, True, "test")
        tags = ctx.registry.get("service", "gov_tags")
        await tags.set_contacts(T, {"owner": "alice"})
        out = await svc.sync(T)
        assert out["imported"] == {T: ["team"]}
        r = await run(f"SELECT comment FROM system.metadata.table_comments WHERE catalog_name='iceberg' "
                      f"AND schema_name='{SCHEMA}' AND table_name='t'")
        text, tail = comments.split_tail(r.rows[0][0])
        assert text == "human text"
        assert tail == {"last_refreshed": "2026-01-01T00:00:00Z", "owner": "alice", "team": "ext-team"}
        again = await svc.sync(T)
        assert again["counts"] == {"noop": 1}
        assert await svc.drift() == []
    finally:
        await run(f"DROP TABLE IF EXISTS {T}")
        await run(f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}")
        await trino.aclose()
