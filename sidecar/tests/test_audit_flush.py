"""Pod audit ingest: buffering, sql_text gating, batch limits, flush to /api/v1/pod_audit_ingest/batch, requeue.

Unit tests use a fake reporter; the end-to-end test runs a real ConsoleReporter over httpx.MockTransport.
"""

from __future__ import annotations

import asyncio
import json
from collections import deque

import httpx
import pytest

from starkey.console_reporter import ConsoleReporter, start_from_env
from starkey.governance import audit
from starkey.governance.audit import (
    INGEST_PATH,
    drain_ingest_records,
    emit_audit_event,
    ingest_dropped_count,
    make_ingest_flusher,
    requeue_ingest_records,
    split_ingest_batches,
)

API = "http://console.test"
TOKEN = "pod-token-audit"


@pytest.fixture(autouse=True)
def _clean_buffer(monkeypatch):
    monkeypatch.delenv("STARKEY_AUDIT_SQL_TEXT", raising=False)
    audit._ingest_buffer.clear()
    monkeypatch.setattr(audit, "_ingest_dropped", 0)
    yield
    audit._ingest_buffer.clear()


def _query(sql: str = "SELECT * FROM iceberg.sales.orders", **extra):
    return emit_audit_event(
        "query",
        engine="trino",
        sql=sql,
        duration_ms=12.5,
        rows_returned=3,
        iceberg_snapshot_id=9,
        auth_principal="alice",
        **extra,
    )


class FakeReporter:
    """Stands in for ConsoleReporter.post_authenticated; `respond` maps a call index to a response or exception."""

    def __init__(self, respond=None):
        self.calls: list[tuple[str, bytes]] = []
        self.respond = respond or (lambda i: httpx.Response(200, json={"inserted": 1}))

    async def post_authenticated(self, path: str, content: bytes):
        i = len(self.calls)
        self.calls.append((path, content))
        result = self.respond(i)
        if isinstance(result, BaseException):
            raise result
        return result


# ---------------------------------------------------------------- buffering and sql_text gate


def test_query_event_is_buffered_without_sql_text_by_default():
    _query()
    records = drain_ingest_records()
    assert len(records) == 1
    rec = records[0]
    assert rec["sql_text"] is None
    assert rec["sql_hash"] and len(rec["sql_hash"]) == 64
    assert rec["engine"] == "trino" and rec["rows"] == 3 and rec["snapshot_id"] == 9
    assert rec["user_name"] == "alice" and rec["duration_ms"] == 12.5


def test_sql_text_is_included_only_when_enabled(monkeypatch):
    monkeypatch.setenv("STARKEY_AUDIT_SQL_TEXT", "true")
    _query("SELECT 1")
    assert drain_ingest_records()[0]["sql_text"] == "SELECT 1"


def test_non_query_and_sqlless_events_are_not_buffered():
    emit_audit_event("auth", auth_principal="bob")  # no sql, not a query
    emit_audit_event("write", sql="INSERT INTO t VALUES (1)")  # sql but not a query event
    assert drain_ingest_records() == []


def test_buffer_drops_oldest_when_full(monkeypatch):
    monkeypatch.setattr(audit, "_ingest_buffer", deque(maxlen=3))
    for i in range(5):
        _query(f"SELECT {i}")
    records = drain_ingest_records()
    assert [r["sql_hash"] for r in records] == [
        audit._sql_hash("SELECT 2"),
        audit._sql_hash("SELECT 3"),
        audit._sql_hash("SELECT 4"),
    ]
    assert ingest_dropped_count() == 2


# ---------------------------------------------------------------- batch limits


def test_split_respects_event_and_byte_limits():
    big = "x" * 1_000_000
    records = [{"sql_hash": str(i), "sql_text": big} for i in range(12)]
    batches = split_ingest_batches(records, max_bytes=4 * 1024 * 1024)
    assert all(len(body) <= 4 * 1024 * 1024 for _, body in batches)
    assert len(batches) >= 3
    assert [r["sql_hash"] for recs, _ in batches for r in recs] == [str(i) for i in range(12)]
    for recs, body in batches:
        assert len(json.loads(body)["events"]) == len(recs)

    small = split_ingest_batches([{"sql_hash": str(i)} for i in range(7)], max_events=3)
    assert [len(recs) for recs, _ in small] == [3, 3, 1]


def test_oversized_single_record_is_dropped_not_sent():
    records = [{"sql_hash": "big", "sql_text": "x" * 2_000_000}, {"sql_hash": "ok"}]
    batches = split_ingest_batches(records, max_bytes=1_000_000)
    sent = [r["sql_hash"] for recs, _ in batches for r in recs]
    assert sent == ["ok"]


# ---------------------------------------------------------------- flusher


async def test_flusher_posts_each_batch_and_empties_buffer():
    _query("SELECT 1")
    _query("SELECT 2")
    reporter = FakeReporter()
    await make_ingest_flusher(reporter)()
    assert [p for p, _ in reporter.calls] == [INGEST_PATH]
    assert len(json.loads(reporter.calls[0][1])["events"]) == 2
    assert drain_ingest_records() == []


async def test_flusher_requeues_on_outage_then_recovers():
    _query("SELECT 1")
    _query("SELECT 2")
    flusher = make_ingest_flusher(FakeReporter(respond=lambda i: httpx.Response(503)))
    await flusher()
    assert len(audit._ingest_buffer) == 2  # nothing lost: requeued for the next tick

    _query("SELECT 3")
    ok = FakeReporter()
    await make_ingest_flusher(ok)()
    events = json.loads(ok.calls[0][1])["events"]
    assert len(events) == 3  # the requeued records go out first, in order


async def test_flusher_requeues_on_rejected_token_and_on_transport_error():
    _query("SELECT 1")
    await make_ingest_flusher(FakeReporter(respond=lambda i: httpx.Response(401)))()
    assert len(drain_ingest_records()) == 1

    _query("SELECT 2")
    await make_ingest_flusher(FakeReporter(respond=lambda i: httpx.ConnectError("down")))()  # never raises
    assert len(drain_ingest_records()) == 1


async def test_flusher_keeps_records_when_pod_not_registered():
    _query("SELECT 1")
    reporter = FakeReporter()
    reporter.post_authenticated = _none  # type: ignore[method-assign]
    await make_ingest_flusher(reporter)()
    assert len(drain_ingest_records()) == 1


async def _none(path, content):
    return None


async def test_failed_batch_requeues_only_unsent_batches(monkeypatch):
    monkeypatch.setattr(audit, "INGEST_MAX_EVENTS_PER_BATCH", 2)
    for i in range(5):
        _query(f"SELECT {i}")
    # first batch succeeds, second fails: the last 3 records must be requeued
    reporter = FakeReporter(respond=lambda i: httpx.Response(200) if i == 0 else httpx.Response(500))
    await make_ingest_flusher(reporter)()
    assert len(reporter.calls) == 2
    assert len(drain_ingest_records()) == 3


def test_requeue_is_bounded_by_buffer_cap(monkeypatch):
    monkeypatch.setattr(audit, "_ingest_buffer", deque(maxlen=4))
    monkeypatch.setattr(audit, "INGEST_BUFFER_MAX", 4)
    requeue_ingest_records([{"sql_hash": str(i)} for i in range(3)])
    requeue_ingest_records([{"sql_hash": str(i)} for i in range(3, 8)])
    assert len(drain_ingest_records()) == 4
    assert ingest_dropped_count() == 4


# ---------------------------------------------------------------- reporter wiring (real ConsoleReporter)


async def wait_until(cond, timeout: float = 3.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not cond():
        if loop.time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


async def test_reporter_flushes_audit_records_to_batch_with_pod_token():
    seen: dict[str, list] = {"batch": [], "heartbeat": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/pod_registry/register":
            return httpx.Response(200, json={"pod_id": "pod-1", "token": TOKEN})
        if request.url.path == "/api/v1/pod_registry/pod-1/heartbeat":
            seen["heartbeat"] += 1
            return httpx.Response(200, json={"ok": True})
        if request.url.path == INGEST_PATH:
            seen["batch"].append((request.headers.get("Authorization"), json.loads(request.content)))
            return httpx.Response(200, json={"inserted": len(json.loads(request.content)["events"])})
        return httpx.Response(404)

    _query("SELECT 1")
    _query("SELECT 2")
    reporter = ConsoleReporter(
        API, transport=httpx.MockTransport(handler), interval_s=0.01, tenant="t", name="pod", version="0.1"
    )
    reporter.add_flusher(make_ingest_flusher(reporter))
    reporter.start()
    await wait_until(lambda: len(seen["batch"]) >= 1)
    await reporter.stop()

    auth, body = seen["batch"][0]
    assert auth == f"Bearer {TOKEN}"
    assert len(body["events"]) == 2
    assert body["events"][0]["engine"] == "trino"


async def test_post_authenticated_is_none_before_registration():
    reporter = ConsoleReporter(API, transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    assert await reporter.post_authenticated(INGEST_PATH, b"{}") is None


async def test_start_from_env_wires_the_audit_flusher(monkeypatch):
    monkeypatch.setenv("STARKEY_CONSOLE_URL", "http://127.0.0.1:9")
    reporter = start_from_env(tenant="t")
    try:
        assert reporter.enabled
        assert len(reporter._flushers) == 1
    finally:
        await reporter.stop()


async def test_start_from_env_without_api_adds_no_flusher(monkeypatch):
    monkeypatch.delenv("STARKEY_CONSOLE_URL", raising=False)
    reporter = start_from_env(tenant="t")
    assert not reporter.enabled and reporter._flushers == []
    await reporter.stop()
