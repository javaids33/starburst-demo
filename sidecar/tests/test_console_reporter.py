"""Unit tests for the Trino Console registration/heartbeat reporter (httpx.MockTransport, no network)."""

from __future__ import annotations

import asyncio
import json

import httpx

from starkey.console_reporter import ConsoleReporter, _normalize_table, start_from_env

API = "http://console.test"
TOKEN = "tok-secret-123"


class FakeConsole:
    """Minimal stand-in for /api/v1/pod_registry with a switchable outage and token rejection."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.registers = 0
        self.heartbeats = 0
        self.down = False
        self.reject_token = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("console unreachable", request=request)
        if request.url.path == "/api/v1/pod_registry/register":
            self.registers += 1
            return httpx.Response(200, json={"pod_id": "pod-1", "token": f"{TOKEN}-{self.registers}"})
        if request.url.path == "/api/v1/pod_registry/pod-1/heartbeat":
            self.heartbeats += 1
            if self.reject_token or request.headers.get("Authorization") != f"Bearer {TOKEN}-{self.registers}":
                return httpx.Response(401, json={"detail": "invalid or missing pod token"})
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={"detail": "not found"})

    def bodies(self, path: str) -> list[dict]:
        return [json.loads(r.content) for r in self.requests if r.url.path == path]


async def wait_until(cond, timeout: float = 3.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not cond():
        if loop.time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


TABLES = [
    {
        "schema": "demo",
        "table": "trips",
        "alias": "trips",
        "row_filter": None,
        "policy_version": None,
        "served_snapshot_id": 42,
        "loaded_rows": 1000,
        "loaded_at": "2026-12-18T10:00:00+00:00",
    }
]


def make(fake: FakeConsole, **kwargs) -> ConsoleReporter:
    kwargs.setdefault("interval_s", 0.01)
    kwargs.setdefault("tenant", "team-alpha")
    kwargs.setdefault("name", "pod-under-test")
    kwargs.setdefault("version", "0.1.0")
    kwargs.setdefault("endpoint", "http://localhost:8080")
    return ConsoleReporter(API, transport=httpx.MockTransport(fake.handler), **kwargs)


async def test_disabled_without_api_url(monkeypatch):
    monkeypatch.delenv("STARKEY_CONSOLE_URL", raising=False)
    reporter = ConsoleReporter(tenant="t")
    assert reporter.enabled is False
    reporter.start()
    assert reporter._task is None
    await reporter.stop()  # no-op, must not raise


async def test_env_var_enables_reporter(monkeypatch):
    monkeypatch.setenv("STARKEY_CONSOLE_URL", "http://env.test/")
    reporter = ConsoleReporter()
    assert reporter.enabled is True
    assert reporter.api_url == "http://env.test"


async def test_register_then_heartbeat_payload_matches_contract():
    fake = FakeConsole()
    seen: list[list[dict]] = []

    def provider():
        seen.append(TABLES)
        return TABLES

    reporter = make(fake, state_provider=provider)
    reporter.start()
    await wait_until(lambda: fake.heartbeats >= 2)
    await reporter.stop()

    register = fake.bodies("/api/v1/pod_registry/register")[0]
    assert register == {
        "tenant": "team-alpha",
        "name": "pod-under-test",
        "version": "0.1.0",
        "endpoint": "http://localhost:8080",
        "heartbeat_interval_s": 1,
    }
    hb_requests = [r for r in fake.requests if r.url.path == "/api/v1/pod_registry/pod-1/heartbeat"]
    assert hb_requests[0].headers["Authorization"] == f"Bearer {TOKEN}-1"
    body = json.loads(hb_requests[0].content)
    assert body == {"tables": TABLES, "swap_count": 0, "error": None}
    assert reporter.registered and reporter.pod_id == "pod-1"


async def test_api_outage_never_raises_and_recovers():
    fake = FakeConsole()
    fake.down = True
    reporter = make(fake, interval_s=0.01, max_backoff_s=0.05)
    reporter.start()
    await asyncio.sleep(0.2)
    assert reporter.registered is False
    assert reporter._task is not None and not reporter._task.done()  # loop survives the outage
    fake.down = False
    await wait_until(lambda: fake.heartbeats >= 1)
    await reporter.stop()
    assert reporter._task.done()
    assert reporter._task.exception() is None


async def test_rejected_token_forces_reregister():
    fake = FakeConsole()
    reporter = make(fake)
    reporter.start()
    await wait_until(lambda: fake.heartbeats >= 1)
    fake.reject_token = True
    await wait_until(lambda: fake.registers >= 2)
    fake.reject_token = False
    await reporter.stop()
    assert fake.registers >= 2


async def test_state_provider_failure_is_reported_as_error():
    fake = FakeConsole()

    def broken():
        raise RuntimeError("boom")

    reporter = make(fake, state_provider=broken)
    reporter.start()
    await wait_until(lambda: fake.heartbeats >= 1)
    await reporter.stop()
    hb = fake.bodies("/api/v1/pod_registry/pod-1/heartbeat")
    assert hb[0]["tables"] == []
    assert "state provider failed" in (hb[0]["error"] or "")


async def test_flushers_run_before_each_heartbeat_and_errors_are_isolated():
    fake = FakeConsole()
    calls: list[str] = []

    async def async_flusher():
        calls.append("async")

    def bad_flusher():
        calls.append("bad")
        raise ValueError("flush failed")

    reporter = make(fake)
    reporter.add_flusher(bad_flusher)
    reporter.add_flusher(async_flusher)
    reporter.record_swap(3)
    reporter.start()
    await wait_until(lambda: fake.heartbeats >= 1)
    await reporter.stop()
    assert calls[:2] == ["bad", "async"]
    assert fake.bodies("/api/v1/pod_registry/pod-1/heartbeat")[0]["swap_count"] == 3


async def test_async_state_provider_and_skipped_invalid_tables():
    fake = FakeConsole()

    async def provider():
        return [{"table": "no_schema"}, {"namespace": "demo", "table": "trips", "loaded_at": 0}]

    reporter = make(fake, state_provider=provider)
    reporter.start()
    await wait_until(lambda: fake.heartbeats >= 1)
    await reporter.stop()
    tables = fake.bodies("/api/v1/pod_registry/pod-1/heartbeat")[0]["tables"]
    assert [(t["schema"], t["table"]) for t in tables] == [("demo", "trips")]
    assert tables[0]["loaded_at"] == "1970-01-01T00:00:00+00:00"


def test_normalize_table_handles_datetime_and_epoch():
    from datetime import UTC, datetime

    dt = datetime(2026, 12, 18, tzinfo=UTC)
    assert _normalize_table({"schema": "a", "table": "b", "loaded_at": dt})["loaded_at"] == dt.isoformat()
    assert _normalize_table({"schema": "a", "table": "b"})["loaded_at"] is None
    assert _normalize_table({"table": "b"}) is None


async def test_start_from_env_without_url_is_noop(monkeypatch):
    monkeypatch.delenv("STARKEY_CONSOLE_URL", raising=False)
    reporter = start_from_env(tenant="team-alpha", version="0.1.0")
    assert reporter.enabled is False and reporter._task is None
    await reporter.stop()


async def test_stop_before_start_is_safe():
    reporter = ConsoleReporter("http://x.test", tenant="t")
    await reporter.stop()
