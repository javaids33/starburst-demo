"""
Structured JSON audit logger — emits to stdout for CloudWatch / Fluent Bit pickup.
Every query, write, push, stream, maintenance, attach, and auth event is logged.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Generator

from starkey.config import settings

logger = logging.getLogger("starkey.audit")
_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(logging.Formatter("%(message)s"))
logger.addHandler(_handler)
logger.setLevel(logging.INFO)
logger.propagate = False


def _sql_hash(sql: str | None) -> str | None:
    if sql is None:
        return None
    normalized = " ".join(sql.split()).strip().lower()
    return hashlib.sha256(normalized.encode()).hexdigest()


def _sql_preview(sql: str | None, max_len: int = 200) -> str | None:
    if sql is None:
        return None
    return sql[:max_len]


def emit_audit_event(
    event_type: str,
    *,
    engine: str | None = None,
    sql: str | None = None,
    tables_accessed: list[str] | None = None,
    tables_written: list[str] | None = None,
    duration_ms: float | None = None,
    rows_scanned: int | None = None,
    bytes_scanned: int | None = None,
    rows_returned: int | None = None,
    bytes_returned: int | None = None,
    engine_routed_reason: str | None = None,
    iceberg_snapshot_id: int | None = None,
    error: str | None = None,
    caller_ip: str = "127.0.0.1",
    auth_principal: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Emit a structured audit event as JSON to stdout. Returns the event dict."""
    import os

    event = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event_type": event_type,
        "tenant_id": settings.tenant_id,
        "pod_name": os.environ.get("POD_NAME", "unknown"),
        "namespace": os.environ.get("POD_NAMESPACE", "unknown"),
        "engine": engine,
        "sql_hash": _sql_hash(sql),
        "sql_preview": _sql_preview(sql),
        "tables_accessed": tables_accessed or [],
        "tables_written": tables_written or [],
        "duration_ms": duration_ms,
        "rows_scanned": rows_scanned,
        "bytes_scanned": bytes_scanned,
        "rows_returned": rows_returned,
        "bytes_returned": bytes_returned,
        "engine_routed_reason": engine_routed_reason,
        "iceberg_snapshot_id": iceberg_snapshot_id,
        "error": error,
        "caller_ip": caller_ip,
        "auth_principal": auth_principal,
    }
    if extra:
        event.update(extra)

    logger.info(json.dumps(event, default=str))
    _buffer_for_ingest(event, sql)
    return event


@contextmanager
def audit_query(
    sql: str,
    engine: str,
    *,
    tables_accessed: list[str] | None = None,
    engine_routed_reason: str | None = None,
    caller_ip: str = "127.0.0.1",
    auth_principal: str | None = None,
) -> Generator[dict[str, Any], None, None]:
    """Context manager that emits an audit event on exit with duration and error tracking."""
    ctx: dict[str, Any] = {
        "rows_scanned": None,
        "bytes_scanned": None,
        "rows_returned": None,
        "bytes_returned": None,
    }
    start = time.monotonic()
    error = None
    try:
        yield ctx
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        duration_ms = (time.monotonic() - start) * 1000
        emit_audit_event(
            "query",
            engine=engine,
            sql=sql,
            tables_accessed=tables_accessed,
            duration_ms=round(duration_ms, 2),
            rows_scanned=ctx.get("rows_scanned"),
            bytes_scanned=ctx.get("bytes_scanned"),
            rows_returned=ctx.get("rows_returned"),
            bytes_returned=ctx.get("bytes_returned"),
            engine_routed_reason=engine_routed_reason,
            error=error,
            caller_ip=caller_ip,
            auth_principal=auth_principal,
        )


# ---------------------------------------------------------------- pod audit ingest (Trino Console)
#
# Query audit events are also kept in a bounded in-memory buffer as pod_audit_ingest records. The flusher from
# make_ingest_flusher() runs before each Trino Console heartbeat (ConsoleReporter.add_flusher) and POSTs the buffered
# records to /api/v1/pod_audit_ingest/batch with the pod's Bearer token. Records are dropped (oldest first) when the
# buffer is full, so a Trino Console outage never grows memory without bound.
#
# sql_text is sent only when STARKEY_AUDIT_SQL_TEXT is truthy (default off); otherwise only the sql_hash leaves the pod.

INGEST_PATH = "/api/v1/pod_audit_ingest/batch"
INGEST_BUFFER_MAX = 10000
INGEST_MAX_EVENTS_PER_BATCH = 5000
INGEST_MAX_BATCH_BYTES = 4 * 1024 * 1024  # server limit is 5 MB; keep headroom
INGEST_SQL_TEXT_MAX_CHARS = 200_000

_ingest_lock = threading.Lock()
_ingest_buffer: deque[dict[str, Any]] = deque(maxlen=INGEST_BUFFER_MAX)
_ingest_dropped = 0
_ingest_log = logging.getLogger("starkey.audit.ingest")


def sql_text_enabled() -> bool:
    return os.environ.get("STARKEY_AUDIT_SQL_TEXT", "").strip().lower() in {"1", "true", "yes", "on"}


def _clip(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text[:limit]


def ingest_record(event: dict[str, Any], sql: str | None) -> dict[str, Any]:
    """Map a query audit event to a pod_audit_ingest batch record (fields clipped to the server limits)."""
    sql_text = None
    if sql is not None and sql_text_enabled():
        sql_text = sql[:INGEST_SQL_TEXT_MAX_CHARS]
    rows = event.get("rows_returned")
    snapshot = event.get("iceberg_snapshot_id")
    duration = event.get("duration_ms")
    return {
        "ts": event.get("ts"),
        "sql_hash": _clip(event.get("sql_hash"), 128),
        "sql_text": sql_text,
        "engine": _clip(event.get("engine"), 64),
        "duration_ms": float(duration) if duration is not None else None,
        "rows": int(rows) if isinstance(rows, int) and rows >= 0 else None,
        "snapshot_id": int(snapshot) if isinstance(snapshot, int) and snapshot >= 0 else None,
        "user_name": _clip(event.get("auth_principal"), 256),
        "error": _clip(event.get("error"), 2000),
    }


def _buffer_for_ingest(event: dict[str, Any], sql: str | None) -> None:
    """Buffer one query event for Trino Console. Never raises: auditing must not fail a query."""
    global _ingest_dropped
    if sql is None or event.get("event_type") != "query":
        return
    try:
        record = ingest_record(event, sql)
    except Exception:  # noqa: BLE001 - defensive: the audit path must never break the caller
        return
    with _ingest_lock:
        if len(_ingest_buffer) == _ingest_buffer.maxlen:
            _ingest_dropped += 1
        _ingest_buffer.append(record)


def drain_ingest_records() -> list[dict[str, Any]]:
    with _ingest_lock:
        records = list(_ingest_buffer)
        _ingest_buffer.clear()
    return records


def requeue_ingest_records(records: list[dict[str, Any]]) -> None:
    """Put unsent records back at the front (oldest first). Overflow beyond the buffer cap is dropped and counted."""
    global _ingest_dropped
    if not records:
        return
    with _ingest_lock:
        combined = list(records) + list(_ingest_buffer)
        if len(combined) > INGEST_BUFFER_MAX:
            _ingest_dropped += len(combined) - INGEST_BUFFER_MAX
            combined = combined[:INGEST_BUFFER_MAX]
        _ingest_buffer.clear()
        _ingest_buffer.extend(combined)


def split_ingest_batches(
    records: list[dict[str, Any]],
    *,
    max_events: int | None = None,
    max_bytes: int | None = None,
) -> list[tuple[list[dict[str, Any]], bytes]]:
    """Group records into request bodies {"events": [...]} that respect the event and byte limits.

    Returns (records, body) pairs so a failed body can be requeued. A single record larger than max_bytes is dropped.
    """
    max_events = INGEST_MAX_EVENTS_PER_BATCH if max_events is None else max_events
    max_bytes = INGEST_MAX_BATCH_BYTES if max_bytes is None else max_bytes
    envelope = len(b'{"events":[]}')
    batches: list[tuple[list[dict[str, Any]], bytes]] = []
    current: list[dict[str, Any]] = []
    encoded: list[bytes] = []
    size = envelope

    def close() -> None:
        body = b'{"events":[' + b",".join(encoded) + b"]}"
        batches.append((current.copy(), body))

    for record in records:
        blob = json.dumps(record, default=str, separators=(",", ":")).encode("utf-8")
        if len(blob) + envelope > max_bytes:
            _ingest_log.warning("dropping oversized pod audit record (%d bytes)", len(blob))
            continue
        if current and (len(current) >= max_events or size + len(blob) + 1 > max_bytes):
            close()
            current, encoded, size = [], [], envelope
        current.append(record)
        encoded.append(blob)
        size += len(blob) + 1
    if current:
        close()
    return batches


def make_ingest_flusher(reporter: Any) -> Callable[[], Awaitable[None]]:
    """Flusher for ConsoleReporter.add_flusher: POSTs buffered audit records to /batch with the pod token.

    `reporter` must expose `post_authenticated(path, content) -> httpx.Response | None` (None when not registered).
    Unsent records are requeued (rejected token, outage, server error). Never raises.
    """

    async def flush() -> None:
        records = drain_ingest_records()
        if not records:
            return
        batches = split_ingest_batches(records)
        for index, (batch_records, body) in enumerate(batches):
            try:
                response = await reporter.post_authenticated(INGEST_PATH, body)
            except Exception as exc:  # noqa: BLE001 - requeue on any transport failure
                _ingest_log.warning("pod audit ingest failed: %s", str(exc)[:200])
                response = None
            if response is None or response.status_code >= 500 or response.status_code in (401, 429):
                pending = [r for recs, _ in batches[index:] for r in recs]
                requeue_ingest_records(pending)
                _ingest_log.warning("pod audit ingest deferred %d records", len(pending))
                return
            if response.status_code == 413 or response.status_code >= 400:
                _ingest_log.warning(
                    "pod audit ingest rejected a batch of %d (HTTP %d)", len(batch_records), response.status_code
                )

    return flush


def ingest_dropped_count() -> int:
    return _ingest_dropped
