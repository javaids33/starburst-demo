"""Real-Postgres CRUD round trip (skipped without STARKEY_TEST_DATABASE_URL)."""

import pytest

from starkey_api.features.pod_policy_compiler.service import PolicyService
from starkey_api.testing.db import make_ctx
from starkey_api.testing.trino import FakeTrino

pytestmark = pytest.mark.pg_features("pod_policy_compiler")


async def test_upsert_list_update_delete(pg_db):
    trino = FakeTrino().when(r"information_schema\.columns", ["column_name"], [["id"], ["email"], ["region"]])
    svc = PolicyService(make_ctx(db=pg_db, trino=trino))
    pol = dict(tenant="acme", schema_name="sales", table_name="orders", row_filter_sql="region = 'eu'",
               deny_columns=["id"], mask_columns={"email": "lower(email)"}, default_deny_pii=False)
    a = await svc.upsert(pol, "admin")
    again = await svc.upsert({**pol, "row_filter_sql": "region = 'us'"}, "admin")
    assert again["id"] == a["id"]  # unique(tenant, schema, table) upserts
    assert (await svc.list_policies("acme"))[0]["mask_columns"] == {"email": 'LOWER("email")'}
    out = await svc.compile_tenant("acme", "admin")
    sel = out["tables"][0]["select_sql"]
    assert sel.startswith('SELECT LOWER("email") AS "email", "region" FROM iceberg.sales.orders')
    assert await svc.delete(a["id"]) is True
    assert await svc.list_policies("acme") == []
