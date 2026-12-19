"""Against real Postgres (skipped without STARKEY_TEST_DATABASE_URL): real gov_tags queue, manual tags untouched."""

from __future__ import annotations

import pytest

from starkey_api.features.gov_ai_fill.service import AiFillService
from starkey_api.features.gov_tags.service import GovTagsService
from starkey_api.testing import make_ctx

pytestmark = pytest.mark.pg_features("gov_tags", "gov_inventory", "gov_ai_fill")

T = "iceberg.demo.users"


async def test_heuristic_suggestions_and_manual_untouched(pg_db):
    ctx = make_ctx(db=pg_db)
    tags = GovTagsService(ctx)
    ctx.registry.register("service", "gov_tags", tags)
    base = ("iceberg", "demo", "users")
    rows = [
        (T, "table", *base, None, None),
        (f"{T}.email", "column", *base, "email", "varchar"),
        (f"{T}.ssn", "column", *base, "ssn", "varchar"),
    ]
    for r in rows:
        await pg_db.execute(
            "INSERT INTO gov_inventory_objects (fqn, level, catalog, schema_name, table_name, column_name, data_type) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)", *r)
    await tags.set_tag(f"{T}.ssn", "sensitivity", "restricted", "manual", "alice")
    out = await AiFillService(ctx).generate(T)
    assert [s["fqn"] for s in out["suggestions"]] == [f"{T}.email"]
    assert (await tags.get_tags(f"{T}.ssn"))[0]["value"] == "restricted"
    pend = await tags.list_suggestions("pending")
    assert [(p["fqn"], p["source"]) for p in pend] == [(f"{T}.email", "ai")]
    assert await AiFillService(ctx).candidates(10) == []  # attempted <24h ago (or tagged)
    assert await AiFillService(ctx).put_settings(True, 5) == {"sampling": True, "max_tables_per_run": 5}
