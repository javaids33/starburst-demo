"""Real-Postgres tests (throwaway schema via pg_db; skipped unless STARKEY_TEST_DATABASE_URL is set).

Covers batch insert + count, token -> pod resolution, p50/p95 on a fixture, and retention deleting only old rows.
"""

from datetime import UTC, datetime, timedelta

import pytest

from starkey_api.features.pod_audit_ingest.service import AuditEventIn, PodAuditService
from starkey_api.features.pod_registry.service import PodRegistryService
from starkey_api.testing.db import make_ctx

pytestmark = pytest.mark.pg_features("pod_registry", "pod_audit_ingest")


async def _pod(db):
    svc = PodRegistryService(make_ctx(db=db))
    reg = await svc.register(tenant="acme", name="orders", version="1.0", endpoint="http://pod:9000")
    return reg


def _ev(ts, duration, **over):
    return AuditEventIn(ts=ts, sql_hash="h", engine=over.pop("engine", "trino"), duration_ms=duration, **over)


async def test_batch_inserts_counts_and_resolves_pod_from_token(pg_db):
    reg = await _pod(pg_db)
    svc = PodAuditService(make_ctx(db=pg_db))
    assert await svc.pod_for_token(reg["token"]) == reg["pod_id"]
    assert await svc.pod_for_token("wrong") is None
    now = datetime.now(UTC)
    n = await svc.ingest(reg["pod_id"], [_ev(now, 10.0), _ev(now, 20.0, error="boom", user_name="bob")])
    assert n == 2
    count = await pg_db.fetchval("SELECT count(*) FROM pod_audit_ingest_events WHERE pod_id = %s", reg["pod_id"])
    assert count == 2


async def test_summary_p50_p95_engine_split_and_error_rate(pg_db):
    reg = await _pod(pg_db)
    svc = PodAuditService(make_ctx(db=pg_db))
    now = datetime.now(UTC)
    durations = [10.0, 20.0, 30.0, 40.0, 100.0]
    events = [_ev(now, d, engine="trino" if i < 4 else "duckdb") for i, d in enumerate(durations)]
    events[0] = _ev(now, 10.0, error="boom", sql_text="SELECT * FROM iceberg.sales.orders")
    await svc.ingest(reg["pod_id"], events)
    out = await svc.summary(reg["pod_id"], 3600)
    assert out["total"] == 5
    assert out["p50_ms"] == 30.0
    assert out["p95_ms"] == 88.0  # percentile_cont(0.95) over 5 sorted values
    assert out["engines"] == [{"engine": "trino", "count": 4}, {"engine": "duckdb", "count": 1}]
    assert out["errors"] == 1 and out["error_rate"] == 0.2
    assert out["top_tables"] == [{"table": "iceberg.sales.orders", "count": 1}]


async def test_retention_deletes_only_rows_older_than_30_days(pg_db):
    reg = await _pod(pg_db)
    svc = PodAuditService(make_ctx(db=pg_db))
    now = datetime.now(UTC)
    await svc.ingest(
        reg["pod_id"],
        [_ev(now - timedelta(days=31), 1.0), _ev(now - timedelta(days=29), 2.0), _ev(now, 3.0)],
    )
    deleted = await svc.purge_old()
    assert deleted == 1
    remaining = await pg_db.fetchval("SELECT count(*) FROM pod_audit_ingest_events WHERE pod_id = %s", reg["pod_id"])
    assert remaining == 2


async def test_pod_delete_cascades_to_audit_rows(pg_db):
    reg = await _pod(pg_db)
    svc = PodAuditService(make_ctx(db=pg_db))
    await svc.ingest(reg["pod_id"], [_ev(datetime.now(UTC), 1.0)])
    await pg_db.execute("DELETE FROM pod_registry_pods WHERE pod_id = %s", reg["pod_id"])
    assert await pg_db.fetchval("SELECT count(*) FROM pod_audit_ingest_events") == 0
