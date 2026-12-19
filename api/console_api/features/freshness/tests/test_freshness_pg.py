"""Real Postgres (CONSOLE_TEST_DATABASE_URL) + real Trino (skipped when :8080 is down)."""

from __future__ import annotations

import socket
from datetime import UTC, datetime, timedelta

import pytest

from console_api.core.settings import Settings
from console_api.core.trino import TrinoClient
from console_api.features.freshness import feeders
from console_api.features.freshness.service import FreshnessService
from console_api.testing import make_ctx

pytestmark = pytest.mark.pg_features("freshness")
T0 = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)


async def test_upsert_semantics_and_view(pg_db):
    svc = FreshnessService(make_ctx(db=pg_db))
    assert await svc.upsert_event("iceberg.demo.t", T0, "alice", "q1")
    assert not await svc.upsert_event("iceberg.demo.t", T0 - timedelta(hours=1), "bob", "q0")  # older: ignored
    got = await svc.get("iceberg.demo.t")
    assert got["last_writer"] == "alice" and got["source"] == "event" and got["kind"] == "table"
    await svc.upsert_snapshot("iceberg", "demo", "t", T0 + timedelta(minutes=5), 77)
    got = await svc.get("iceberg.demo.t")
    assert got["last_snapshot_id"] == 77 and got["source"] == "snapshot"
    await svc.upsert_snapshot("iceberg", "demo", "t", T0 - timedelta(days=1), 5)  # older snapshot: ignored
    assert (await svc.get("iceberg.demo.t"))["last_snapshot_id"] == 77
    await svc.set_kind("iceberg.demo.t", "mv")
    await svc.upsert_snapshot("iceberg", "demo", "t", T0 + timedelta(minutes=9), 78)
    assert (await svc.get("iceberg.demo.t"))["kind"] == "mv"  # scan never downgrades mv
    await svc.upsert_snapshot("iceberg", "demo", "empty", None, None)
    assert (await svc.get("iceberg.demo.empty"))["last_data_change_at"] is None
    assert await svc.mark_dropped("iceberg", [("demo", "t")]) == 1
    rows = await pg_db.fetch(f'SELECT * FROM "{pg_db.public_schema}".console_freshness')
    assert [r["table_name"] for r in rows] == ["t"] and rows[0]["age_minutes"] is not None
    assert [r["fqn"] for r in await svc.list(stale_minutes=60)] == ["iceberg.demo.t"]


async def test_event_batch_via_watermark(pg_db):
    await pg_db.execute(
        "INSERT INTO query_events (query_id, state, query_type, user_name, output_table, written_rows, end_time, "
        "completed_seq, sql, internal) VALUES "
        "('e1','FINISHED','INSERT','alice','iceberg.demo.w',3,%s,1,'INSERT INTO w VALUES 1',false),"
        "('e2','FINISHED','ALTER_TABLE_EXECUTE','alice','iceberg.demo.w',3,%s,2,'ALTER TABLE w EXECUTE x',false),"
        "('e3','FINISHED','INSERT','console','iceberg.demo.int',3,%s,3,'INSERT INTO int VALUES 1',true)",
        T0, T0 + timedelta(hours=1), T0,
    )
    ctx = make_ctx(db=pg_db)
    svc = FreshnessService(ctx)
    assert await feeders.process_events(ctx, svc) == (2, 1)  # internal row excluded by watermark.batch
    got = await svc.get("iceberg.demo.w")
    assert got["last_data_change_at"] == T0 and got["last_query_id"] == "e1"
    assert await svc.get("iceberg.demo.int") is None


def _trino_up() -> bool:
    try:
        socket.create_connection(("localhost", 8080), timeout=0.5).close()
        return True
    except OSError:
        return False


@pytest.mark.skipif(not _trino_up(), reason="Trino not reachable")
async def test_scan_live_trino(pg_db):
    trino = TrinoClient("http://localhost:8080")
    ctx = make_ctx(db=pg_db, trino=trino, settings=Settings())
    svc = FreshnessService(ctx)
    schema = "scratch_freshness"
    try:
        await trino.execute_checked(f"CREATE SCHEMA IF NOT EXISTS iceberg.{schema}", source="console-internal")
        await trino.execute_checked(f"CREATE TABLE iceberg.{schema}.a (x int)", source="console-internal")
        await trino.execute_checked(f"INSERT INTO iceberg.{schema}.a VALUES 1", source="console-internal")
        await trino.execute_checked(f"CREATE TABLE iceberg.{schema}.b (x int)", source="console-internal")
        await trino.execute_checked(f"CREATE VIEW iceberg.{schema}.v AS SELECT * FROM iceberg.{schema}.a",
                                    source="console-internal")
        res = await feeders.scan_once(ctx, svc)
        assert "iceberg" in res["catalogs"], res
        a = await svc.get(f"iceberg.{schema}.a")
        assert a["source"] == "snapshot" and a["last_snapshot_id"] is not None
        assert (datetime.now(UTC) - a["last_data_change_at"]) < timedelta(minutes=5)
        assert await svc.get(f"iceberg.{schema}.b") is not None  # CREATE TABLE writes an empty append snapshot
        assert (await svc.get(f"iceberg.{schema}.v"))["kind"] == "view"
        before = a["last_data_change_at"]
        await trino.execute_checked(f"ALTER TABLE iceberg.{schema}.a EXECUTE optimize", source="console-internal")
        await feeders.scan_once(ctx, svc)
        assert (await svc.get(f"iceberg.{schema}.a"))["last_data_change_at"] == before
        await trino.execute_checked(f"DROP TABLE iceberg.{schema}.b", source="console-internal")
        await feeders.scan_once(ctx, svc)
        row = await pg_db.fetchrow("SELECT dropped FROM freshness_tables WHERE table_name = 'b'")
        assert row["dropped"] is True
    finally:
        for stmt in (f"DROP VIEW IF EXISTS iceberg.{schema}.v", f"DROP TABLE IF EXISTS iceberg.{schema}.a",
                     f"DROP TABLE IF EXISTS iceberg.{schema}.b", f"DROP SCHEMA IF EXISTS iceberg.{schema}"):
            await trino.execute(stmt, source="console-internal")
        await trino.aclose()


async def test_view_scan_leaves_managed_mv_freshness(pg_db):
    """A managed-MV view is stamped by its refreshes; the view scan's newest-upstream time must not replace it."""
    svc = FreshnessService(make_ctx(db=pg_db))
    await svc.upsert_event("iceberg.demo.mv", T0, "alice", "q1")
    await svc.set_kind("iceberg.demo.mv", "mv")
    await svc.upsert_view("iceberg", "demo", "mv", T0 + timedelta(hours=2))
    got = await svc.get("iceberg.demo.mv")
    assert got["kind"] == "mv" and got["last_data_change_at"] == T0
    await svc.upsert_view("iceberg", "demo", "plain", T0)
    assert (await svc.get("iceberg.demo.plain"))["kind"] == "view"
