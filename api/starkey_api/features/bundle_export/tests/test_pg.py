"""History table on real Postgres (skipped without STARKEY_TEST_DATABASE_URL)."""

import pytest

from starkey_api.features.bundle_export import format as fmt
from starkey_api.features.bundle_export import service, startup
from starkey_api.testing.db import make_ctx
from starkey_api.testing.trino import FakeTrino

pytestmark = pytest.mark.pg_features("bundle_export")


async def test_history_roundtrip(pg_db, monkeypatch):
    monkeypatch.setenv("STARKEY_BUNDLE_KEY", "pg-key")
    t = FakeTrino().when(r"^SHOW SCHEMAS", rows=[["demo"]])
    ctx = make_ctx(db=pg_db, trino=t)
    await startup(ctx)
    res = await service.create_export(ctx, {"schemas": ["iceberg.demo"], "providers": ["schemas"]}, "admin")
    blob, row = await service.get_blob(ctx, res["id"])
    assert fmt.verify(blob, "pg-key") == [] and row["sha256"] == res["sha256"]
    items = await service.list_exports(ctx)
    assert [i["id"] for i in items] == [res["id"]] and items[0]["signed"] is True
