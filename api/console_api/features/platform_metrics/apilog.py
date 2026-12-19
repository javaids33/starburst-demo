# ruff: noqa: E501
"""API 401/403 counts, taken from the `console.access` log line the request middleware already writes.

    rid=<id> user=<user|-> method=<M> path=<path> status=<code> ms=<n>

A logging handler (attached in on_startup) counts denials in memory; the worker flushes them to platform_metrics_api.
No core file changes. Counts since process start only, so a restart loses at most one flush interval."""

from __future__ import annotations

import logging
import re
import threading
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

LINE_RE = re.compile(r"user=(?P<user>\S+) .*?status=(?P<status>\d{3})")
WATCHED = (401, 403)
_lock = threading.Lock()
_counts: dict[tuple[datetime, int, str], int] = defaultdict(int)
_handler: logging.Handler | None = None


def parse(line: str) -> tuple[str, int] | None:
    m = LINE_RE.search(line)
    if not m or int(m.group("status")) not in WATCHED:
        return None
    return m.group("user"), int(m.group("status"))


def record(user: str, status: int, now: datetime | None = None) -> None:
    hr = (now or datetime.now(UTC)).replace(minute=0, second=0, microsecond=0)
    with _lock:
        _counts[(hr, status, user.lower())] += 1


class _Handler(logging.Handler):
    def emit(self, rec: logging.LogRecord) -> None:
        try:
            hit = parse(rec.getMessage())
        except Exception:
            return
        if hit:
            record(*hit)


def attach() -> None:
    global _handler
    if _handler is None:
        _handler = _Handler(level=logging.INFO)
        logging.getLogger("console.access").addHandler(_handler)


def drain() -> dict[tuple[datetime, int, str], int]:
    with _lock:
        out = dict(_counts)
        _counts.clear()
    return out


async def flush(db: Any) -> int:
    pending = drain()
    if not pending:
        return 0
    try:
        await db.executemany(
            "INSERT INTO platform_metrics_api (hour, status, user_name, n) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (hour, status, user_name) DO UPDATE SET n = platform_metrics_api.n + EXCLUDED.n",
            [(*k, n) for k, n in pending.items()])
    except Exception:
        with _lock:
            for k, n in pending.items():
                _counts[k] += n
        raise
    return sum(pending.values())
