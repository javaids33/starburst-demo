"""Migration + real store round trip against Postgres (skipped without STARKEY_TEST_DATABASE_URL)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from starkey_api.features.import_sql import service

pytestmark = pytest.mark.pg_features("import_sql")


async def test_preview_roundtrip_and_claim(pg_db: Any) -> None:
    ctx = SimpleNamespace(db=pg_db)
    files = [
        {"path": "a.sql", "sql": "CREATE TABLE c.s.x AS SELECT 1 AS id"},
        {"path": "b.sql", "sql": "SELECT * FROM c.s.x"},
    ]
    out = await service.store_preview(ctx, files, "t", None, None, "ana")
    row = await service.get_batch(pg_db, out["batch_id"])
    assert row["proposal"]["edges"][0]["from"] == "a" and row["applied"] is False
    first = await pg_db.fetchrow(
        "UPDATE import_sql_batches SET applied = true WHERE id = %s AND NOT applied RETURNING id", row["id"])
    second = await pg_db.fetchrow(
        "UPDATE import_sql_batches SET applied = true WHERE id = %s AND NOT applied RETURNING id", row["id"])
    assert first is not None and second is None
