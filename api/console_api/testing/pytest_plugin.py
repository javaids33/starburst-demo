"""Trino Console pytest plugin (auto-loaded through the `pytest11` entry point in api/pyproject.toml).

- registers markers `integration` and `pg_features`
- auto-skips `integration` tests when the API on :8700 (CONSOLE_API_URL) is not reachable
- provides fixtures pg_db, fake_db, fake_ctx
- on Windows, uses the selector event loop (psycopg async does not support the proactor loop)
"""

from __future__ import annotations

import asyncio
import os
import socket
import sys
from urllib.parse import urlparse

import pytest

from .db import fake_ctx, fake_db, pg_db  # noqa: F401  (fixtures)

API_URL_ENV = "CONSOLE_API_URL"
DEFAULT_API_URL = "http://localhost:8700"

_api_up_cache: bool | None = None


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "integration: needs the running stack (auto-skipped when :8700 is down)")
    config.addinivalue_line("markers", "pg_features(*ids): feature migrations the pg_db fixture applies")
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def api_is_up(timeout: float = 0.5) -> bool:
    global _api_up_cache
    if _api_up_cache is None:
        u = urlparse(os.environ.get(API_URL_ENV, DEFAULT_API_URL))
        host, port = u.hostname or "localhost", u.port or 8700
        try:
            with socket.create_connection((host, port), timeout=timeout):
                _api_up_cache = True
        except OSError:
            _api_up_cache = False
    return _api_up_cache


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    integration = [i for i in items if i.get_closest_marker("integration") is not None]
    if not integration or api_is_up():
        return
    skip = pytest.mark.skip(
        reason=f"integration: Trino Console API not reachable at {os.environ.get(API_URL_ENV, DEFAULT_API_URL)}"
    )
    for item in integration:
        item.add_marker(skip)
