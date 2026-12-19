"""Real Trino + Postgres: versioned CTAS, atomic view swap, staleness, retention, failure handling."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from console_api.core.trino import TrinoClient
from console_api.features.managed_mv import service
from console_api.testing.db import make_ctx

pytestmark = [
    pytest.mark.integration,
    pytest.mark.pg_features("jobs", "schedules", "freshness", "lineage", "incidents", "managed_mv"),
]

SCHEMA = "scratch_managed_mv_api"
CAT = "iceberg"


@pytest.fixture
async def trino_real() -> Any:
    t = TrinoClient("http://localhost:8080")
    try:
        await t.execute_checked("SELECT 1")
    except Exception as e:
        pytest.skip(f"trino unavailable: {e}")
    await t.execute_checked(f"CREATE SCHEMA IF NOT EXISTS {CAT}.{SCHEMA}")
    for tbl in ("src",):
        await t.execute_checked(f"DROP TABLE IF EXISTS {CAT}.{SCHEMA}.{tbl}")
    await t.execute_checked(f"CREATE TABLE {CAT}.{SCHEMA}.src AS SELECT * FROM tpch.tiny.nation")
    yield t
    res = await t.execute_checked(f"SHOW TABLES FROM {CAT}.{SCHEMA}")
    for (name,) in res.rows:
        for kind in ("VIEW", "TABLE"):
            try:
                await t.execute_checked(f'DROP {kind} IF EXISTS {CAT}.{SCHEMA}."{name}"')
            except Exception:
                pass
    await t.execute_checked(f"DROP SCHEMA IF EXISTS {CAT}.{SCHEMA}")
    await t.aclose()


async def test_end_to_end(pg_db: Any, trino_real: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "SNAPSHOT_POLL_S", 0.0)
    ctx = make_ctx(db=pg_db, trino=trino_real, admins="admin")
    t = trino_real
    mv = await service.create_mv(ctx, {
        "catalog": CAT, "schema_name": SCHEMA, "name": "mv_n", "owner": "console",
        "description": "per region", "definition_sql":
        f"SELECT regionkey, count(*) AS n FROM {CAT}.{SCHEMA}.src GROUP BY regionkey",
    }, "console")
    assert mv["depends_on"] == [f"{CAT}.{SCHEMA}.src"]
    first = await service.refresh_now(ctx, mv["id"])
    assert first["version"] == 1 and first["source_snapshots"]
    r = await t.execute_checked(f"SELECT sum(n) FROM {CAT}.{SCHEMA}.mv_n")
    assert int(r.rows[0][0]) == 25
    assert (await service.staleness(ctx, mv["id"]))["stale"] is False

    # concurrent readers never see empty/partial data while we refresh repeatedly
    bad: list[Any] = []
    stop = False

    async def reader() -> None:
        while not stop:
            rr = await t.execute_checked(f"SELECT sum(n), count(*) FROM {CAT}.{SCHEMA}.mv_n")
            total, cnt = rr.rows[0]
            if total is None or int(cnt) == 0 or int(total) not in (25, 26):
                bad.append(rr.rows[0])

    task = asyncio.create_task(reader())
    await t.execute_checked(f"INSERT INTO {CAT}.{SCHEMA}.src SELECT * FROM tpch.tiny.nation WHERE nationkey = 0")
    assert (await service.staleness(ctx, mv["id"]))["stale"] is True
    for _ in range(3):
        await service.refresh_now(ctx, mv["id"])
    stop = True
    await task
    assert bad == []
    assert (await service.staleness(ctx, mv["id"]))["stale"] is False
    r = await t.execute_checked(f"SELECT sum(n) FROM {CAT}.{SCHEMA}.mv_n")
    assert int(r.rows[0][0]) == 26

    # comment tail visible, only 2 versions remain
    c = await t.execute_checked(
        "SELECT comment FROM system.metadata.table_comments "
        f"WHERE catalog_name = '{CAT}' AND schema_name = '{SCHEMA}' AND table_name = 'mv_n'")
    assert '"mv":true' in c.rows[0][0] and "last_refreshed" in c.rows[0][0] and c.rows[0][0].startswith("per region")
    tables = sorted(x[0] for x in (await t.execute_checked(f"SHOW TABLES FROM {CAT}.{SCHEMA}")).rows)
    assert tables == ["mv_n", "mv_n__v3", "mv_n__v4", "src"]

    # a failing refresh keeps the previous version live
    boom = f"SELECT 1 / (count(*) - count(*)) AS n FROM {CAT}.{SCHEMA}.src"
    await service.update_mv(ctx, mv["id"], {"definition_sql": boom})
    with pytest.raises(service.MvRefreshError):
        await service.refresh_now(ctx, mv["id"])
    r = await t.execute_checked(f"SELECT count(*) FROM {CAT}.{SCHEMA}.mv_n")
    assert int(r.rows[0][0]) == 5
    assert (await pg_db.fetchval("SELECT live_version FROM managed_mv_defs WHERE id = %s", mv["id"])) == 4
    tables = sorted(x[0] for x in (await t.execute_checked(f"SHOW TABLES FROM {CAT}.{SCHEMA}")).rows)
    assert "mv_n__v5" not in tables


async def test_append_incremental(pg_db: Any, trino_real: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "SNAPSHOT_POLL_S", 0.0)
    ctx = make_ctx(db=pg_db, trino=trino_real, admins="admin")
    t = trino_real
    mv = await service.create_mv(ctx, {
        "catalog": CAT, "schema_name": SCHEMA, "name": "mv_inc", "owner": "console",
        "refresh_mode": "append_incremental", "incremental_key": "nationkey",
        "definition_sql": f"SELECT nationkey, name FROM {CAT}.{SCHEMA}.src",
    }, "console")
    await service.refresh_now(ctx, mv["id"])
    await t.execute_checked(f"INSERT INTO {CAT}.{SCHEMA}.src VALUES (100, 'NEWLAND', 0, 'x')")
    out = await service.refresh_now(ctx, mv["id"])
    assert out["version"] == 1
    r = await t.execute_checked(f"SELECT count(*), max(nationkey) FROM {CAT}.{SCHEMA}.mv_inc")
    assert [int(x) for x in r.rows[0]] == [26, 100]
    await service.refresh_now(ctx, mv["id"])  # nothing new: no duplicates
    r = await t.execute_checked(f"SELECT count(*) FROM {CAT}.{SCHEMA}.mv_inc")
    assert int(r.rows[0][0]) == 26
