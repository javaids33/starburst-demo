"""Live checks against the shared Trino: a scratch Iceberg table in iceberg.scratch_storage_growth.

total_bytes must equal the SUM(file_size_in_bytes) of "t$files", and an insert followed by a resample must grow it.
Run with -m integration (the scratch schema is created and dropped by the test).
"""

from __future__ import annotations

import os

import pytest

from console_api.core.trino import TrinoClient
from console_api.features.storage_growth.service import sample_table

TRINO_URL = os.environ.get("CONSOLE_TEST_TRINO_URL", "http://localhost:8080")
SCHEMA = "scratch_storage_growth"
TABLE = "growth_probe"

pytestmark = pytest.mark.integration


@pytest.fixture
async def trino():
    client = TrinoClient(TRINO_URL)
    try:
        await client.execute(f"DROP TABLE IF EXISTS iceberg.{SCHEMA}.{TABLE}")
        await client.execute(f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}")
        await client.execute_checked(f"CREATE SCHEMA iceberg.{SCHEMA}")
        await client.execute_checked(f"CREATE TABLE iceberg.{SCHEMA}.{TABLE} (id bigint, payload varchar)")
        yield client
    finally:
        await client.execute(f"DROP TABLE IF EXISTS iceberg.{SCHEMA}.{TABLE}")
        await client.execute(f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}")
        await client.aclose()


async def test_total_bytes_matches_files_and_growth_after_insert(trino):
    await trino.execute_checked(
        f"INSERT INTO iceberg.{SCHEMA}.{TABLE} SELECT x, lpad('a', 200, 'a') FROM unnest(sequence(1, 5000)) AS t(x)"
    )
    first = await sample_table(trino, "iceberg", SCHEMA, TABLE)
    files = await trino.execute_checked(
        f'SELECT sum(file_size_in_bytes), count(*), sum(record_count) FROM iceberg.{SCHEMA}."{TABLE}$files"'
    )
    assert first["total_bytes"] == int(files.rows[0][0])
    assert first["file_count"] == int(files.rows[0][1])
    assert first["record_count"] == 5000
    assert first["snapshot_count"] >= 1
    assert first["location"]

    await trino.execute_checked(
        f"INSERT INTO iceberg.{SCHEMA}.{TABLE} SELECT x, lpad('b', 200, 'b') FROM unnest(sequence(1, 5000)) AS t(x)"
    )
    second = await sample_table(trino, "iceberg", SCHEMA, TABLE)
    assert second["total_bytes"] > first["total_bytes"]
    assert second["snapshot_count"] == first["snapshot_count"] + 1
    assert second["record_count"] == 10000
