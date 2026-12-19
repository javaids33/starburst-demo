"""Unit tests (FakeDb, no Postgres): token auth, batch insert + count, 5MB limit, summary math, retention, sqlglot."""

from datetime import UTC, datetime, timedelta

from console_api.features.pod_audit_ingest.service import (
    MAX_BATCH_BYTES,
    PodAuditService,
    extract_tables,
    hash_token,
)
from console_api.features.pod_audit_ingest.service import (
    RETENTION_DAYS as RETENTION,
)
from console_api.testing.db import FakeDb, app_client, make_ctx

T0 = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)
POD = "7b1e3c52-9d1a-4f3e-8a57-2c6f0e9d1a11"
TOKEN = "pod-token-for-tests"
PREFIX = "/api/v1/pod_audit_ingest"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _event(**over):
    base = {
        "ts": T0.isoformat(),
        "sql_hash": "h1",
        "sql_text": None,
        "engine": "trino",
        "duration_ms": 12.5,
        "rows": 3,
        "snapshot_id": 7,
        "user_name": "alice",
        "error": None,
    }
    return {**base, **over}


def _db() -> FakeDb:
    def token_row(sql, args):
        if args and args[0] == hash_token(TOKEN):
            return [{"pod_id": POD, "token_sha256": hash_token(TOKEN)}]
        return []

    return (
        FakeDb()
        .when(r"WHERE token_sha256 = %s", token_row)
        .when(r"SELECT 1 AS ok FROM pod_registry_pods", lambda sql, args: [{"ok": 1}] if args[0] == POD else [])
        .when(
            r"percentile_cont",
            [{"total": 4, "p50_ms": 10.0, "p95_ms": 40.0, "errors": 1}],
        )
        .when(
            r"GROUP BY 1 ORDER BY count",
            [{"engine": "trino", "count": 3}, {"engine": "unknown", "count": 1}],
        )
        .when(
            r"sql_text IS NOT NULL",
            [
                {"sql_text": "SELECT * FROM iceberg.sales.orders o JOIN iceberg.sales.customers c ON o.c = c.id"},
                {"sql_text": "SELECT count(*) FROM sales.orders"},
                {"sql_text": "WITH t AS (SELECT 1) SELECT * FROM t"},
            ],
        )
    )


# ---------------------------------------------------------------- sqlglot top tables


def test_extract_tables_canonical_and_cte_excluded():
    tables = extract_tables("SELECT * FROM Iceberg.Sales.Orders o JOIN sales.customers c ON 1=1")
    assert "iceberg.sales.orders" in tables
    assert "sales.customers" in tables


def test_extract_tables_skips_cte_references_and_bad_sql():
    assert extract_tables("WITH t AS (SELECT 1 AS x) SELECT * FROM t") == []
    assert extract_tables("this is not sql ((((") == []


# ---------------------------------------------------------------- batch ingest


async def test_batch_rejects_missing_or_bad_token_with_401():
    async with app_client(["pod_registry", "pod_audit_ingest"], db=_db()) as c:
        r = await c.post(f"{PREFIX}/batch", json={"events": [_event()]})
        assert r.status_code == 401
        r = await c.post(f"{PREFIX}/batch", json={"events": [_event()]}, headers={"Authorization": "Bearer nope"})
        assert r.status_code == 401


async def test_batch_inserts_and_returns_count():
    db = _db()
    async with app_client(["pod_registry", "pod_audit_ingest"], db=db) as c:
        r = await c.post(
            f"{PREFIX}/batch", json={"events": [_event(), _event(sql_hash="h2", error="boom")]}, headers=AUTH
        )
    assert r.status_code == 200
    assert r.json() == {"inserted": 2}
    inserts = db.calls("INSERT INTO pod_audit_ingest_events")
    assert len(inserts) == 2
    assert inserts[0][1][0] == POD  # pod resolved from the token, never from the body


async def test_batch_over_5mb_is_413():
    db = _db()
    big = "x" * (MAX_BATCH_BYTES + 1)
    async with app_client(["pod_registry", "pod_audit_ingest"], db=db) as c:
        r = await c.post(f"{PREFIX}/batch", json={"events": [_event(sql_text=big)]}, headers=AUTH)
    assert r.status_code == 413
    assert db.calls("INSERT INTO pod_audit_ingest_events") == []


async def test_batch_invalid_body_is_422():
    async with app_client(["pod_registry", "pod_audit_ingest"], db=_db()) as c:
        r = await c.post(f"{PREFIX}/batch", json={"events": [_event(duration_ms=-1)]}, headers=AUTH)
    assert r.status_code == 422


async def test_empty_batch_inserts_nothing():
    db = _db()
    async with app_client(["pod_registry", "pod_audit_ingest"], db=db) as c:
        r = await c.post(f"{PREFIX}/batch", json={"events": []}, headers=AUTH)
    assert r.status_code == 200 and r.json() == {"inserted": 0}
    assert db.calls("INSERT INTO pod_audit_ingest_events") == []


# ---------------------------------------------------------------- summary


async def test_summary_computes_qps_percentiles_engines_error_rate_and_tables():
    async with app_client(["pod_registry", "pod_audit_ingest"], db=_db()) as c:
        r = await c.get(f"{PREFIX}/summary", params={"pod_id": POD, "window_s": 400})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 4
    assert body["qps"] == 0.01  # 4 queries over 400 s
    assert body["p50_ms"] == 10.0 and body["p95_ms"] == 40.0
    assert body["errors"] == 1 and body["error_rate"] == 0.25
    assert body["engines"] == [{"engine": "trino", "count": 3}, {"engine": "unknown", "count": 1}]
    tables = {t["table"]: t["count"] for t in body["top_tables"]}
    assert tables == {"iceberg.sales.orders": 1, "iceberg.sales.customers": 1, "sales.orders": 1}
    assert body["sql_text_events"] == 3


async def test_summary_unknown_pod_404_and_bad_uuid_422():
    async with app_client(["pod_registry", "pod_audit_ingest"], db=_db()) as c:
        r = await c.get(f"{PREFIX}/summary", params={"pod_id": "00000000-0000-4000-8000-000000000000"})
        assert r.status_code == 404
        r = await c.get(f"{PREFIX}/summary", params={"pod_id": "not-a-uuid"})
        assert r.status_code == 422


async def test_summary_empty_window_has_no_percentiles():
    db = FakeDb().when(r"percentile_cont", [{"total": 0, "p50_ms": None, "p95_ms": None, "errors": 0}])
    svc = PodAuditService(make_ctx(db=db), now=lambda: T0)
    out = await svc.summary(POD, 3600)
    assert out["total"] == 0 and out["qps"] == 0.0 and out["error_rate"] == 0.0
    assert out["p50_ms"] is None and out["p95_ms"] is None and out["top_tables"] == []


# ---------------------------------------------------------------- retention


class _PurgeDb(FakeDb):
    """Returns scripted rowcounts for the DELETE batches."""

    def __init__(self, counts):
        super().__init__()
        self._counts = list(counts)

    async def execute(self, sql, *args):
        self.executed.append((sql, args))
        return self._counts.pop(0)


async def test_purge_deletes_only_rows_older_than_retention_in_batches():
    db = _PurgeDb([5000, 5000, 12])
    svc = PodAuditService(make_ctx(db=db), now=lambda: T0)
    deleted = await svc.purge_old()
    assert deleted == 10012
    cutoff = T0 - timedelta(days=RETENTION)
    deletes = db.calls("DELETE FROM pod_audit_ingest_events")
    assert len(deletes) == 3
    assert all(args[0] == cutoff for _, args in deletes)
