"""Against the shared Trino (localhost:8080) and Postgres: export a scratch schema, drop it, import it back."""

from __future__ import annotations

import os

import pytest

from starkey_api.core.trino import get_trino
from starkey_api.features.bundle_export import startup as export_startup
from starkey_api.features.bundle_export.service import create_export
from starkey_api.features.bundle_import import service
from starkey_api.testing.db import make_ctx

pytestmark = [pytest.mark.integration, pytest.mark.pg_features("bundle_export", "bundle_import")]
SCHEMA = "scratch_bundle_import_api"
TRINO_URL = os.environ.get("STARKEY_TEST_TRINO_URL", "http://localhost:8080")


async def test_export_then_import_into_empty_schema(pg_db, monkeypatch):
    monkeypatch.setenv("STARKEY_BUNDLE_KEY", "int-key")
    t = get_trino(TRINO_URL)
    ctx = make_ctx(db=pg_db, trino=t, admins="admin")

    async def run(sql):
        return await t.execute_checked(sql, source="starkey-bundle_import-test")

    try:
        await run(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
        await run(f"CREATE TABLE iceberg.{SCHEMA}.t (id bigint COMMENT 'the id', name varchar) COMMENT 'tbl'")
        await run(f"CREATE VIEW iceberg.{SCHEMA}.v AS SELECT id FROM iceberg.{SCHEMA}.t")
        await export_startup(ctx)
        exp = await create_export(ctx, {"schemas": [f"iceberg.{SCHEMA}"]}, "admin")
        from starkey_api.features.bundle_export.service import get_blob

        blob, _ = await get_blob(ctx, exp["id"])
        await run(f"DROP VIEW iceberg.{SCHEMA}.v")
        await run(f"DROP TABLE iceberg.{SCHEMA}.t")
        await run(f"DROP SCHEMA iceberg.{SCHEMA}")

        plan = await service.create_plan(ctx, blob, "admin")
        assert {i["action"] for i in plan["items"]} <= {"create", "blocked"}
        assert (await run(f"SHOW SCHEMAS FROM iceberg LIKE '{SCHEMA}'")).rows == []  # dry run created nothing
        first = await service.apply_plan(ctx, plan["id"], [], "fail")
        assert first["status"] == "applied", first
        # comments were blocked (objects absent at plan time): re-plan, apply the rest
        await service.replan(ctx, plan["id"])
        second = await service.apply_plan(ctx, plan["id"], [], "fail")
        assert second["status"] == "applied", second
        rows = (
            await run(
                "SELECT comment FROM system.metadata.table_comments WHERE catalog_name='iceberg' "
                f"AND schema_name='{SCHEMA}' AND table_name='t'"
            )
        ).rows
        assert rows == [["tbl"]]
        again = await service.create_plan(ctx, blob, "admin")
        assert {i["action"] for i in again["items"]} == {"noop"}, again["items"]
    finally:
        for sql in (
            f"DROP VIEW IF EXISTS iceberg.{SCHEMA}.v",
            f"DROP TABLE IF EXISTS iceberg.{SCHEMA}.t",
            f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}",
        ):
            try:
                await run(sql)
            except Exception:  # noqa: BLE001
                pass
