"""Real-Postgres checks of the rollup upsert (replay guard) and the read-model SQL (needs CONSOLE_TEST_DATABASE_URL)."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import pytest

from console_api.features.dataset_heat import config as cfgmod
from console_api.features.dataset_heat import rollup, service
from console_api.testing import make_ctx

pytestmark = [
    pytest.mark.skipif(not os.environ.get("CONSOLE_TEST_DATABASE_URL"), reason="CONSOLE_TEST_DATABASE_URL not set"),
    pytest.mark.pg_features("dataset_heat"),
]


def ev(seq: int, days_ago: float, table: str = "iceberg.s.t", user: str = "ana", source: str = "superset") -> dict:
    return {"completed_seq": seq, "input_tables": [table], "tables": [table], "user_name": user, "source": source,
            "output_table": None, "state": "FINISHED", "end_time": datetime.now(UTC) - timedelta(days=days_ago)}


async def test_replaying_a_batch_does_not_double_count(pg_db):
    cells = rollup.aggregate([ev(1, 0.1), ev(2, 0.1)])
    await rollup.store(pg_db, cells)
    await rollup.store(pg_db, cells)  # crash-and-replay of the same batch
    n = await pg_db.fetchval("SELECT sum(reads) FROM dataset_heat_daily")
    assert n == 2
    await rollup.store(pg_db, rollup.aggregate([ev(3, 0.1)]))
    assert await pg_db.fetchval("SELECT sum(reads) FROM dataset_heat_daily") == 3


async def test_read_model_windows_users_tools(pg_db):
    batch = [ev(i, 0.5) for i in range(1, 12)]
    batch += [ev(20, 20, user="bo", source="tableau"), ev(21, 60, table="iceberg.s.old")]
    await rollup.store(pg_db, rollup.aggregate(batch))
    await pg_db.execute(
        "INSERT INTO dataset_heat_objects (fqn, catalog, schema_name, name) VALUES "
        "('iceberg.s.t','iceberg','s','t'), ('iceberg.s.old','iceberg','s','old'), "
        "('iceberg.s.never','iceberg','s','never')")
    rows, meta = await service.build_rows(make_ctx(db=pg_db), cfgmod.merge({"hot_reads_7d": 10}))
    by = {r["fqn"]: r for r in rows}
    t = by["iceberg.s.t"]
    assert (t["reads_7d"], t["reads_30d"], t["users_30d"], t["tools_30d"]) == (11, 12, 2, 2)
    assert t["rating"] == "hot" and sorted(t["tools"]) == ["superset", "tableau"]
    assert by["iceberg.s.old"]["rating"] == "cold" and by["iceberg.s.old"]["reads_90d"] == 1
    assert by["iceberg.s.never"]["never_read"] and meta["history_days"] >= 60
    assert meta["sources"]["lineage"] in (True, False)
