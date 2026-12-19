"""Integration: compiled select against a scratch Iceberg table on the shared Trino (masked values, excluded rows)."""

import os

import pytest

from starkey_api.core.trino import TrinoClient
from starkey_api.features.pod_policy_compiler.service import PolicyService, build_select, normalize_policy
from starkey_api.testing.db import make_ctx

pytestmark = pytest.mark.integration
SCHEMA = "scratch_pod_policy_api"


async def test_masked_values_and_excluded_rows():
    # host-side run: the in-container Trino hostname from settings does not resolve here
    trino = TrinoClient(os.environ.get("STARKEY_TEST_TRINO_URL", "http://localhost:8080"))
    await trino.execute_checked(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}", source="starkey-internal")
    try:
        await trino.execute_checked(
            f"CREATE TABLE iceberg.{SCHEMA}.orders AS SELECT * FROM (VALUES "
            "(1, 'a@x.com', '111', 'eu'), (2, 'b@x.com', '222', 'us'), (3, 'c@x.com', '333', 'eu')) "
            "AS t(id, email, ssn, region)", source="starkey-internal")
        svc = PolicyService(make_ctx(trino=trino))
        pol = normalize_policy(
            tenant="acme", schema_name=SCHEMA, table_name="orders", row_filter_sql="region = 'eu' AND id <> 3",
            deny_columns=["ssn"], mask_columns={"email": "to_hex(sha256(to_utf8(email)))"})
        compiled = await svc.compile_policy(pol, "admin", dry_run=True)
        res = await trino.execute_checked(compiled["select_sql"], source="starkey-internal")
        assert [c.name for c in res.columns] == ["id", "email", "region"]
        assert len(res.rows) == 1 and res.rows[0][0] == 1
        assert res.rows[0][1] != "a@x.com" and len(res.rows[0][1]) == 64
        assert build_select  # imported for parity with the unit tests
    finally:
        await trino.execute(f"DROP TABLE IF EXISTS iceberg.{SCHEMA}.orders", source="starkey-internal")
        await trino.execute(f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}", source="starkey-internal")
        await trino.aclose()
