"""Against the shared Trino (localhost:8080): export a scratch schema and re-execute its DDL in a fresh one."""

from __future__ import annotations

import os

import pytest

from starkey_api.core.trino import get_trino
from starkey_api.features.bundle_export import format as fmt
from starkey_api.features.bundle_export import startup
from starkey_api.features.bundle_export.service import create_export
from starkey_api.testing.db import make_ctx

from .conftest import MemHistoryDb

pytestmark = pytest.mark.integration
SCHEMA = "scratch_bundle_export"
TRINO_URL = os.environ.get("STARKEY_TEST_TRINO_URL", "http://localhost:8080")


async def test_export_ddl_reexecutes_in_empty_schema(monkeypatch):
    monkeypatch.setenv("STARKEY_BUNDLE_KEY", "int-key")
    t = get_trino(TRINO_URL)
    ctx = make_ctx(db=MemHistoryDb(), trino=t)

    async def run(sql):
        return await t.execute_checked(sql, source="starkey-bundle_export-test")

    try:
        await run(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
        await run(f"CREATE TABLE iceberg.{SCHEMA}.t (id bigint COMMENT 'the id', name varchar) COMMENT 'tbl'")
        await run(f"CREATE VIEW iceberg.{SCHEMA}.v AS SELECT id FROM iceberg.{SCHEMA}.t")
        await run(f"INSERT INTO iceberg.{SCHEMA}.t VALUES (1, 'x')")
        await startup(ctx)
        res = await create_export(ctx, {"schemas": [f"iceberg.{SCHEMA}"]}, "admin")
        blob = bytes(next(iter(ctx.db.rows.values()))["blob"])
        assert fmt.verify(blob, "int-key") == []
        _, files = fmt.read(blob)
        names = {f["path"] for f in res["files"]}
        assert {f"ddl/iceberg/{SCHEMA}/t.sql", f"ddl/iceberg/{SCHEMA}/v.sql", f"schemas/iceberg/{SCHEMA}.sql",
                f"comments/iceberg/{SCHEMA}/t.sql"} <= names
        ddl_t = files[f"ddl/iceberg/{SCHEMA}/t.sql"].decode()
        assert "location" not in ddl_t and "s3://" not in ddl_t
        # drop everything, then re-run schemas -> ddl -> comments
        await run(f"DROP VIEW iceberg.{SCHEMA}.v")
        await run(f"DROP TABLE iceberg.{SCHEMA}.t")
        await run(f"DROP SCHEMA iceberg.{SCHEMA}")
        for prefix in ("schemas/", "ddl/", "comments/"):
            for p in sorted(files):
                if p.startswith(prefix) and prefix != "ddl/" or (p.startswith("ddl/") and prefix == "ddl/"):
                    for stmt in [s for s in files[p].decode().split(";\n") if s.strip()]:
                        await run(stmt)
        rows = (await run(f"SELECT comment FROM system.metadata.table_comments WHERE catalog_name='iceberg' "
                          f"AND schema_name='{SCHEMA}' AND table_name='t'")).rows
        assert rows == [["tbl"]]
        # data is never exported
        assert (await run(f"SELECT count(*) FROM iceberg.{SCHEMA}.t")).rows == [[0]]
    finally:
        for sql in (f"DROP VIEW IF EXISTS iceberg.{SCHEMA}.v", f"DROP TABLE IF EXISTS iceberg.{SCHEMA}.t",
                    f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}"):
            await t.execute(sql, source="starkey-bundle_export-test")
