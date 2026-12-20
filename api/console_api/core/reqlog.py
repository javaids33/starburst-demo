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

WRITE_GUARD_MARK = b"outside the team's grants"  # 422 body of the workflow_rbac write guard (a policy denial)
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
FOLLOWUP_WINDOW_S = 3600.0  # after a denial, successful writes by that user are kept as retry evidence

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


def classify_access(
    recent: dict[str, float], method: str, status: int, guard_body: bool, user: str, now: float | None = None
) -> bool | None:
    """True = a denial to record, False = a follow-up success to record, None = nothing to record.

    `recent` maps user -> monotonic time of their last denial; it lives on the app (app.state), not in the module."""
    now = time.monotonic() if now is None else now
    if status in (401, 403) or (status == 422 and guard_body):
        recent[user] = now
        return True
    if method in WRITE_METHODS and 200 <= status < 300:
        last = recent.get(user)
        if last is not None:
            if now - last <= FOLLOWUP_WINDOW_S:
                return False
            recent.pop(user, None)
    return None


async def record_access(
    scope: dict[str, Any], rid: str, user: str, method: str, path: str, status: int, guard_body: bool
) -> None:
    """Best effort: a failure here never affects the response. Needs the app's ctx.db (absent in bare tests)."""
    state = getattr(scope.get("app"), "state", None)
    db = getattr(getattr(state, "ctx", None), "db", None)
    if db is None:
        return
    if not hasattr(state, "access_recent_denied"):
        state.access_recent_denied = {}
    denied = classify_access(state.access_recent_denied, method, status, guard_body, user)
    if denied is None:
        return
    try:
        await db.execute(
            "INSERT INTO core_access_events (user_name, method, path, status, rid, denied) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            user, method, path[:300], status, rid, denied)
    except Exception:
        access_log.debug("could not record access event", exc_info=True)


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
        guard_body = False
        started = time.perf_counter()

        async def send_with_id(msg: dict[str, Any]) -> None:
            nonlocal status, guard_body
            if msg["type"] == "http.response.body" and status == 422 and WRITE_GUARD_MARK in (msg.get("body") or b""):
                guard_body = True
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
            if status in (401, 403, 422) or 200 <= status < 300:
                await record_access(scope, rid, _user_of(scope), scope.get("method", "-"), path, status, guard_body)
            _rid.reset(token)
