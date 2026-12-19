"""The only path from Trino Console to Trino (HTTP client protocol)."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any
from urllib.parse import quote, unquote

import httpx

from .reqlog import current_request_id, rid_or_dash

log = logging.getLogger("console.trino")

TOKEN_TTL_S = 600
START_WAIT_S = 2.0


@dataclass
class Column:
    name: str
    type: str


@dataclass
class TrinoError:
    message: str
    error_name: str | None = None
    error_type: str | None = None
    error_code: int | None = None
    line: int | None = None
    column: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "message": self.message,
            "error_name": self.error_name,
            "error_type": self.error_type,
            "error_code": self.error_code,
            "line": self.line,
            "column": self.column,
        }


@dataclass
class QueryResult:
    query_id: str | None = None
    state: str = "QUEUED"
    columns: list[Column] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    error: TrinoError | None = None
    stats: dict[str, Any] = field(default_factory=dict)
    next_token: str | None = None
    update_type: str | None = None
    set_session: dict[str, str] = field(default_factory=dict)
    reset_session: list[str] = field(default_factory=list)


class TrinoQueryError(Exception):
    def __init__(self, error: TrinoError, result: QueryResult | None = None):
        super().__init__(error.message)
        self.error = error
        self.result = result


@dataclass
class _Run:
    """Server-side cursor state for one in-flight query."""

    query_id: str | None = None
    next_uri: str | None = None
    state: str = "QUEUED"
    columns: list[Column] = field(default_factory=list)
    buffer: list[list[Any]] = field(default_factory=list)
    error: TrinoError | None = None
    stats: dict[str, Any] = field(default_factory=dict)
    update_type: str | None = None
    set_session: dict[str, str] = field(default_factory=dict)
    reset_session: list[str] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)
    token: str | None = None
    expires: float = 0.0
    started: float = field(default_factory=time.monotonic)


def _hdr(user: str, source: str | None = None, catalog: str | None = None, schema: str | None = None,
         client_tags: list[str] | None = None, session: dict[str, Any] | None = None) -> dict[str, str]:
    h = {"X-Trino-User": user}
    if source:
        h["X-Trino-Source"] = source
    if catalog:
        h["X-Trino-Catalog"] = catalog
    if schema:
        h["X-Trino-Schema"] = schema
    tags = list(client_tags or [])
    rid = current_request_id()
    if rid and f"rid:{rid}" not in tags:
        tags.append(f"rid:{rid}")  # lands in query_events.client_tags: API request <-> Trino query
    if tags:
        h["X-Trino-Client-Tags"] = ",".join(tags)
    if session:
        h["X-Trino-Session"] = ",".join(f"{k}={quote(str(v), safe='')}" for k, v in session.items())
    return h


def _default_user() -> str:
    try:
        from console_api.core.settings import get_settings

        return get_settings().trino_user
    except Exception:  # api_core not present / misconfigured
        return "console"


def _log_query(res: QueryResult, sql: str, source: str, user: str) -> None:
    one_line = " ".join(sql.split())[:120]
    log.info("rid=%s trino_query_id=%s source=%s user=%s state=%s sql=%s",
             rid_or_dash(), res.query_id or "-", source or "-", user, res.state, one_line)


class TrinoClient:
    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None,
                 request_timeout_s: float = 60.0):
        self.base_url = base_url.rstrip("/")
        self._http = httpx.AsyncClient(transport=transport, timeout=request_timeout_s)
        self._runs: dict[str, _Run] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    # ---- low level -------------------------------------------------------------------------
    def _absorb(self, run: _Run, resp: httpx.Response) -> None:
        for v in resp.headers.get_list("x-trino-set-session"):
            k, _, val = v.partition("=")
            run.set_session[k.strip()] = unquote(val)
            if k.strip() in run.reset_session:
                run.reset_session.remove(k.strip())
        for v in resp.headers.get_list("x-trino-clear-session"):
            name = v.strip()
            run.set_session.pop(name, None)
            if name not in run.reset_session:
                run.reset_session.append(name)
        try:
            body = resp.json()
        except ValueError:
            run.error = TrinoError(f"HTTP {resp.status_code}: {resp.text[:500]}", "HTTP_ERROR", "EXTERNAL")
            run.next_uri = None
            run.state = "FAILED"
            return
        if resp.status_code >= 400 or not isinstance(body, dict):
            run.error = TrinoError(f"HTTP {resp.status_code}: {resp.text[:500]}", "HTTP_ERROR", "EXTERNAL")
            run.next_uri = None
            run.state = "FAILED"
            return
        run.query_id = body.get("id", run.query_id)
        if body.get("columns"):
            run.columns = [Column(c["name"], c.get("type", "")) for c in body["columns"]]
        if body.get("data"):
            run.buffer.extend(body["data"])
        st = body.get("stats") or {}
        run.stats = st
        run.state = st.get("state", run.state)
        if body.get("updateType"):
            run.update_type = body["updateType"]
        run.next_uri = body.get("nextUri")
        err = body.get("error")
        if err:
            loc = err.get("errorLocation") or {}
            run.error = TrinoError(
                err.get("message", ""), err.get("errorName"), err.get("errorType"),
                err.get("errorCode"), loc.get("lineNumber"), loc.get("columnNumber"),
            )
            run.state = "FAILED"
            run.next_uri = None
        elif run.next_uri is None and run.state not in ("FAILED", "CANCELED"):
            run.state = "FINISHED"

    async def _pump(self, run: _Run, max_rows: int | None, deadline: float | None) -> bool:
        """Advance until max_rows buffered, the query ends, or the deadline passes.
        Returns False on deadline."""
        while run.next_uri and (max_rows is None or len(run.buffer) < max_rows):
            if deadline is not None and time.monotonic() >= deadline:
                return False
            try:
                resp = await self._http.get(run.next_uri, headers=run.headers)
            except httpx.HTTPError as e:
                run.error = TrinoError(f"transport error: {e}", "TRANSPORT_ERROR", "EXTERNAL")
                run.next_uri = None
                run.state = "FAILED"
                break
            if resp.status_code in (502, 503, 504):
                await asyncio.sleep(0.05)
                continue
            self._absorb(run, resp)
        return True

    async def _post(self, sql: str, headers: dict[str, str]) -> _Run:
        run = _Run(headers={"X-Trino-User": headers["X-Trino-User"]})
        try:
            resp = await self._http.post(f"{self.base_url}/v1/statement", content=sql.encode(), headers=headers)
        except httpx.HTTPError as e:
            run.error = TrinoError(f"transport error: {e}", "TRANSPORT_ERROR", "EXTERNAL")
            run.state = "FAILED"
            return run
        self._absorb(run, resp)
        return run

    async def _cancel_uri(self, run: _Run) -> None:
        try:
            if run.next_uri:
                await self._http.delete(run.next_uri, headers=run.headers)
            elif run.query_id:
                await self._http.delete(f"{self.base_url}/v1/query/{run.query_id}", headers=run.headers)
        except httpx.HTTPError:
            pass
        run.next_uri = None

    def _result(self, run: _Run, rows: list[list[Any]], token: str | None = None) -> QueryResult:
        stats = dict(run.stats)
        elapsed = stats.get("elapsedTimeMillis")
        if elapsed is None:
            elapsed = int((time.monotonic() - run.started) * 1000)
        stats["elapsed_ms"] = elapsed
        stats["rows"] = len(rows)
        return QueryResult(
            query_id=run.query_id, state=run.state, columns=list(run.columns), rows=rows,
            error=run.error, stats=stats, next_token=token, update_type=run.update_type,
            set_session=dict(run.set_session), reset_session=list(run.reset_session),
        )

    # ---- public API ------------------------------------------------------------------------
    async def execute(self, sql: str, *, user: str | None = None, source: str = "console",
                      catalog: str | None = None, schema: str | None = None,
                      client_tags: list[str] | None = None, session: dict[str, Any] | None = None,
                      max_rows: int | None = None, timeout_s: float | None = None) -> QueryResult:
        user = user or _default_user()
        res = await self._execute(sql, _hdr(user, source, catalog, schema, client_tags, session), max_rows, timeout_s)
        _log_query(res, sql, source, user)
        return res

    async def _execute(self, sql: str, headers: dict[str, str], max_rows: int | None,
                       timeout_s: float | None) -> QueryResult:
        deadline = time.monotonic() + timeout_s if timeout_s else None
        run = await self._post(sql, headers)
        completed = await self._pump(run, max_rows, deadline)
        if not completed:
            await self._cancel_uri(run)
            run.error = TrinoError(f"query exceeded timeout of {timeout_s}s and was cancelled",
                                   "CONSOLE_TIMEOUT", "USER_ERROR")
            run.state = "FAILED"
            return self._result(run, run.buffer)
        rows = run.buffer
        if max_rows is not None and len(rows) > max_rows:
            rows = rows[:max_rows]
        if max_rows is not None and run.next_uri and run.error is None:
            await self._cancel_uri(run)  # stop the remainder
            run.state = "FINISHED"
        return self._result(run, rows)

    async def execute_checked(self, sql: str, **kw: Any) -> QueryResult:
        res = await self.execute(sql, **kw)
        if res.error:
            raise TrinoQueryError(res.error, res)
        return res

    def _gc(self) -> None:
        now = time.monotonic()
        for qid in [q for q, r in self._runs.items() if r.expires < now]:
            del self._runs[qid]

    def _page(self, run: _Run, max_rows: int) -> QueryResult:
        rows, run.buffer = run.buffer[:max_rows], run.buffer[max_rows:]
        more = bool(run.buffer) or (run.next_uri is not None and run.error is None)
        token = None
        if more and run.query_id:
            token = uuid.uuid4().hex
            run.token = token
            run.expires = time.monotonic() + TOKEN_TTL_S
            self._runs[run.query_id] = run
        elif run.query_id:
            self._runs.pop(run.query_id, None)
        res = self._result(run, rows, token)
        if more:
            res.state = "RUNNING" if res.state in ("FINISHED",) else res.state
        return res

    async def start(self, sql: str, *, user: str | None = None, source: str = "console",
                    catalog: str | None = None, schema: str | None = None,
                    client_tags: list[str] | None = None, session: dict[str, Any] | None = None,
                    max_rows: int = 1000) -> QueryResult:
        """Run for up to 2s; return the first page plus an opaque next_token if more remains."""
        self._gc()
        user = user or _default_user()
        run = await self._post(sql, _hdr(user, source, catalog, schema, client_tags, session))
        await self._pump(run, max_rows, time.monotonic() + START_WAIT_S)
        res = self._page(run, max_rows)
        _log_query(res, sql, source, user)  # state as of the first page (RUNNING if more pages follow)
        return res

    async def fetch_page(self, query_id: str, token: str, max_rows: int = 1000, wait_s: float = 30.0) -> QueryResult:
        self._gc()
        run = self._runs.get(query_id)
        if run is None or run.token != token:
            return QueryResult(query_id=query_id, state="FAILED", error=TrinoError(
                "unknown or expired token", "CONSOLE_BAD_TOKEN", "USER_ERROR"))
        run.token = None
        await self._pump(run, max_rows, time.monotonic() + wait_s)
        return self._page(run, max_rows)

    async def cancel(self, query_id: str) -> bool:
        run = self._runs.pop(query_id, None)
        try:
            if run and run.next_uri:
                r = await self._http.delete(run.next_uri, headers=run.headers)
            else:
                r = await self._http.delete(f"{self.base_url}/v1/query/{query_id}",
                                            headers={"X-Trino-User": _default_user()})
        except httpx.HTTPError:
            return False
        return r.status_code < 300

    async def get_query_info(self, query_id: str, user: str | None = None) -> dict[str, Any] | None:
        r = await self._http.get(f"{self.base_url}/v1/query/{query_id}",
                                 headers={"X-Trino-User": user or _default_user()})
        if r.status_code == 404:
            return None
        r.raise_for_status()
        d = r.json()
        qs = d.get("queryStats") or {}
        return {
            "query_id": d.get("queryId"),
            "state": d.get("state"),
            "query": d.get("query"),
            "user": (d.get("session") or {}).get("user"),
            "source": (d.get("session") or {}).get("source"),
            "catalog": (d.get("session") or {}).get("catalog"),
            "schema": (d.get("session") or {}).get("schema"),
            "error_code": d.get("errorCode"),
            "failure_info": d.get("failureInfo"),
            "stats": {
                "elapsed_time": qs.get("elapsedTime"),
                "queued_time": qs.get("queuedTime"),
                "execution_time": qs.get("executionTime"),
                "cpu_time": qs.get("totalCpuTime"),
                "processed_input_bytes": qs.get("processedInputDataSize"),
                "processed_input_rows": qs.get("processedInputPositions"),
                "peak_user_memory": qs.get("peakUserMemoryReservation"),
                "output_rows": qs.get("outputPositions"),
            },
        }

    async def rest_get(self, path: str, user: str | None = None) -> Any:
        r = await self._http.get(f"{self.base_url}{path}", headers={"X-Trino-User": user or _default_user()})
        r.raise_for_status()
        try:
            return r.json()
        except ValueError:
            return r.text


@lru_cache(maxsize=8)
def _factory(base_url: str) -> TrinoClient:
    return TrinoClient(base_url)


def get_trino(base_url: str | None = None) -> TrinoClient:
    """Cached factory; default http://{trino_host}:{trino_port}."""
    if base_url is None:
        try:
            from console_api.core.settings import get_settings

            s = get_settings()
            base_url = f"http://{s.trino_host}:{s.trino_port}"
        except Exception:
            base_url = "http://trino:8080"
    return _factory(base_url)
