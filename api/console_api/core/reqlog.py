"""Request correlation: X-Request-Id in/out, a contextvar for the current id, one access line per request.

    rid=<id> user=<user|-> method=<M> path=<path?query> status=<code> ms=<duration>   (logger console.access)

core.trino reads `current_request_id()` to tag every statement it submits (`rid:<id>` client tag) and to log
`console.trino` lines with the same id. Outside a request (workers, startup) the id is None and logs say rid=-.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from contextvars import ContextVar
from typing import Any

HEADER = "X-Request-Id"
_HEADER_LC = HEADER.lower().encode()
_VALID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")  # keeps ids safe for log lines and Trino client tags (no commas)
QUIET_PATHS = ("/api/v1/health", "/api/v1/events/trino")  # logged only when status >= 400

access_log = logging.getLogger("console.access")
_rid: ContextVar[str | None] = ContextVar("console_request_id", default=None)


def current_request_id() -> str | None:
    return _rid.get()


def set_request_id(rid: str | None) -> None:
    _rid.set(rid)


def rid_or_dash() -> str:
    return _rid.get() or "-"


def new_request_id() -> str:
    return uuid.uuid4().hex[:12]


def _incoming_id(scope: dict[str, Any]) -> str | None:
    for k, v in scope.get("headers", ()):
        if k == _HEADER_LC:
            val = v.decode("latin-1").strip()
            return val if _VALID.match(val) else None
    return None


def _user_of(scope: dict[str, Any]) -> str:
    state = scope.get("state") or {}
    user = state.get("console_user") if isinstance(state, dict) else None
    if user:
        return str(user)
    for k, v in scope.get("headers", ()):
        if k == b"x-console-user":
            return v.decode("latin-1").strip().replace(" ", "_") or "-"
    return "-"


class RequestIdMiddleware:
    """Pure ASGI middleware (so the contextvar is visible to handlers): id in/out + access log."""

    def __init__(self, app: Any, quiet_paths: tuple[str, ...] = QUIET_PATHS):
        self.app = app
        self.quiet_paths = quiet_paths

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        rid = _incoming_id(scope) or new_request_id()
        token = _rid.set(rid)
        scope.setdefault("state", {})  # shared with request.state, so we can read the resolved user afterwards
        status = 500
        started = time.perf_counter()

        async def send_with_id(msg: dict[str, Any]) -> None:
            nonlocal status
            if msg["type"] == "http.response.start":
                status = msg["status"]
                headers = [(k, v) for k, v in msg.get("headers", []) if k.lower() != _HEADER_LC]
                headers.append((_HEADER_LC, rid.encode()))
                msg = {**msg, "headers": headers}
            await send(msg)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            path = scope.get("path", "")
            if status >= 400 or not path.startswith(self.quiet_paths):
                qs = scope.get("query_string", b"").decode("latin-1")
                access_log.info(
                    "rid=%s user=%s method=%s path=%s status=%d ms=%d",
                    rid,
                    _user_of(scope),
                    scope.get("method", "-"),
                    path + (f"?{qs}" if qs else ""),
                    status,
                    round((time.perf_counter() - started) * 1000),
                )
            _rid.reset(token)
