"""Trino Console registration and heartbeat reporter for the starkey pod.

The reporter registers this pod with the Trino Console control plane
(POST /api/v1/pod_registry/register) and then heartbeats
(POST /api/v1/pod_registry/{pod_id}/heartbeat, Bearer token) with the tables
the pod currently serves.

Guarantees:
- No-op unless an API URL is configured (argument or env STARKEY_CONSOLE_URL).
- Runs as a background task; start() never blocks readiness.
- Never raises into the host application: every failure is logged, recorded in
  the next heartbeat's `error` field and retried with exponential backoff.
- A rejected token (HTTP 401, e.g. the pod row was deleted) forces a re-register.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

import httpx

log = logging.getLogger("starkey.console_reporter")

REGISTER_PATH = "/api/v1/pod_registry/register"
HEARTBEAT_PATH = "/api/v1/pod_registry/{pod_id}/heartbeat"
HTTP_TIMEOUT_S = 5.0
MAX_BACKOFF_S = 120.0
STOP_TIMEOUT_S = 5.0

# Returns the tables the pod serves (sync or async). Each item is a mapping with
# schema (or namespace), table, alias, row_filter, policy_version,
# served_snapshot_id, loaded_rows, loaded_at (datetime, ISO string or epoch seconds).
StateProvider = Callable[[], Any]
# Called before every heartbeat (sync or async), e.g. to flush audit buffers.
Flusher = Callable[[], Any]


def _describe(exc: BaseException) -> str:
    text = str(exc) or type(exc).__name__
    return text[:300]


def _normalize_table(t: Mapping[str, Any]) -> dict[str, Any] | None:
    schema = t.get("schema") or t.get("namespace")
    table = t.get("table")
    if not schema or not table:
        return None
    loaded_at = t.get("loaded_at")
    if isinstance(loaded_at, datetime):
        loaded_at = loaded_at.isoformat()
    elif isinstance(loaded_at, int | float) and not isinstance(loaded_at, bool):
        loaded_at = datetime.fromtimestamp(loaded_at, tz=UTC).isoformat()
    return {
        "schema": str(schema),
        "table": str(table),
        "alias": t.get("alias"),
        "row_filter": t.get("row_filter"),
        "policy_version": t.get("policy_version"),
        "served_snapshot_id": t.get("served_snapshot_id"),
        "loaded_rows": t.get("loaded_rows"),
        "loaded_at": loaded_at,
    }


class ConsoleReporter:
    """Registers the pod with Trino Console and keeps it heartbeating."""

    def __init__(
        self,
        api_url: str | None = None,
        *,
        tenant: str = "default",
        name: str = "starkey",
        version: str | None = None,
        endpoint: str | None = None,
        interval_s: float = 15,
        state_provider: StateProvider | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        max_backoff_s: float = MAX_BACKOFF_S,
    ) -> None:
        if api_url is None:
            api_url = os.environ.get("STARKEY_CONSOLE_URL", "")
        self.api_url = (api_url or "").strip().rstrip("/")
        self.tenant = tenant or "default"
        self.name = name or "starkey"
        self.version = version
        self.endpoint = endpoint
        self.interval_s = float(interval_s)
        self.max_backoff_s = float(max_backoff_s)
        self.swap_count = 0
        self.pod_id: str | None = None
        self._token: str | None = None
        self._error: str | None = None
        self._state_provider = state_provider
        self._flushers: list[Flusher] = []
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.api_url)

    @property
    def registered(self) -> bool:
        return self._token is not None

    def add_flusher(self, flusher: Flusher) -> None:
        """Register a callable run before each heartbeat (extension point for audit ingest)."""
        self._flushers.append(flusher)

    def record_swap(self, count: int = 1) -> None:
        """Count snapshot swaps; reported as swap_count on the next heartbeat."""
        self.swap_count += count

    def start(self) -> None:
        """Start the background loop on the running event loop. No-op when disabled."""
        if not self.enabled or self._task is not None:
            return
        self._task = asyncio.get_running_loop().create_task(self.run(), name="console-reporter")
        log.info("console reporter started for tenant=%s name=%s", self.tenant, self.name)

    async def stop(self) -> None:
        """Signal the loop to exit and wait briefly for it."""
        self._stop_event.set()
        task = self._task
        if task is None:
            return
        try:
            await asyncio.wait_for(task, timeout=STOP_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 - includes TimeoutError; the reporter must never break shutdown
            log.debug("console reporter did not stop cleanly: %s", _describe(exc))

    async def run(self) -> None:
        """Register, then heartbeat until stop() is called. Never raises."""
        if not self.enabled:
            return
        self._client = httpx.AsyncClient(base_url=self.api_url, timeout=HTTP_TIMEOUT_S, transport=self._transport)
        failures = 0
        try:
            while not self._stop_event.is_set():
                try:
                    ok = await self._tick()
                except Exception as exc:  # noqa: BLE001 - defensive: the loop must survive anything
                    ok = False
                    self._error = f"reporter error: {_describe(exc)}"
                    log.warning("console reporter tick failed: %s", self._error)
                if ok:
                    failures = 0
                    delay = self.interval_s
                else:
                    failures += 1
                    delay = min(self.max_backoff_s, self.interval_s * (2 ** min(failures, 16)))
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
                except TimeoutError:
                    pass
        finally:
            await self._client.aclose()
            self._client = None

    async def post_authenticated(self, path: str, content: bytes) -> httpx.Response | None:
        """POST a JSON body to a Trino Console path with the pod's Bearer token (used by flushers, e.g. audit ingest).

        Returns None when the pod is not registered or the reporter is not running. Transport errors propagate to
        the caller, which decides whether to retry.
        """
        if self._client is None or not self.registered:
            return None
        return await self._client.post(
            path,
            content=content,
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
        )

    async def _tick(self) -> bool:
        if not self.registered and not await self._register():
            return False
        return await self._heartbeat()

    async def _register(self) -> bool:
        assert self._client is not None
        body = {
            "tenant": self.tenant,
            "name": self.name,
            "version": self.version,
            "endpoint": self.endpoint,
            "heartbeat_interval_s": int(min(3600, max(1, round(self.interval_s)))),
        }
        try:
            r = await self._client.post(REGISTER_PATH, json=body)
            r.raise_for_status()
            data = r.json()
            pod_id, token = str(data["pod_id"]), str(data["token"])
        except Exception as exc:  # noqa: BLE001 - any failure is retried with backoff
            self._error = f"register failed: {_describe(exc)}"
            log.warning("console register failed: %s", _describe(exc))
            return False
        self.pod_id, self._token = pod_id, token
        self._error = None
        log.info("registered with Trino Console as pod %s", pod_id)
        return True

    async def _heartbeat(self) -> bool:
        assert self._client is not None
        for flusher in self._flushers:
            try:
                result = flusher()
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:  # noqa: BLE001 - a flusher must not stop heartbeats
                log.warning("console flusher failed: %s", _describe(exc))
        tables = await self._collect_tables()
        body = {"tables": tables, "swap_count": self.swap_count, "error": self._error}
        try:
            r = await self._client.post(
                HEARTBEAT_PATH.format(pod_id=self.pod_id),
                json=body,
                headers={"Authorization": f"Bearer {self._token}"},
            )
            if r.status_code == 401:
                log.warning("console rejected the pod token; will re-register")
                self.pod_id, self._token = None, None
                return False
            r.raise_for_status()
        except Exception as exc:  # noqa: BLE001 - any failure is retried with backoff
            self._error = f"heartbeat failed: {_describe(exc)}"
            log.warning("console heartbeat failed: %s", _describe(exc))
            return False
        self._error = None
        return True

    async def _collect_tables(self) -> list[dict[str, Any]]:
        if self._state_provider is None:
            return []
        try:
            result = await asyncio.to_thread(self._state_provider)
            if inspect.isawaitable(result):
                result = await result
        except Exception as exc:  # noqa: BLE001 - a broken provider reports an error, not a crash
            self._error = f"state provider failed: {_describe(exc)}"
            log.warning("console state provider failed: %s", _describe(exc))
            return []
        tables = []
        for item in result or []:
            normalized = _normalize_table(item)
            if normalized is None:
                log.warning("console skipped a table without schema/table: %r", item)
                continue
            tables.append(normalized)
        return tables


def start_from_env(
    *,
    tenant: str | None = None,
    version: str | None = None,
    state_provider: StateProvider | None = None,
) -> ConsoleReporter:
    """Build a reporter from env (STARKEY_CONSOLE_URL, STARKEY_POD_NAME, STARKEY_POD_ENDPOINT), start it and return it.

    Returns a disabled (no-op) reporter when STARKEY_CONSOLE_URL is unset, so callers can always call stop().
    """
    reporter = ConsoleReporter(
        tenant=tenant or os.environ.get("STARKEY_TENANT_ID", "default"),
        name=os.environ.get("STARKEY_POD_NAME", "starkey"),
        version=version,
        endpoint=os.environ.get("STARKEY_POD_ENDPOINT") or None,
        state_provider=state_provider,
    )
    if reporter.enabled:
        # pod_audit_ingest: ship buffered query audit records on each heartbeat tick
        from starkey.governance.audit import make_ingest_flusher

        reporter.add_flusher(make_ingest_flusher(reporter))
    reporter.start()
    return reporter
