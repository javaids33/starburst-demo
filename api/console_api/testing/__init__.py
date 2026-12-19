"""Trino Console test kit. See testing/db.py (api_core), testing/trino.py (api_trino), testing/events.py (api_events)."""

from .db import FakeDb, app_client, assert_run_finished_once, make_ctx, temp_db

__all__ = ["FakeDb", "app_client", "assert_run_finished_once", "make_ctx", "temp_db"]

try:  # api_trino
    from .trino import FakeTrino  # type: ignore[import-not-found]  # noqa: F401

    __all__.append("FakeTrino")
except ImportError:  # pragma: no cover - sibling not merged yet
    pass

try:  # api_events
    from .events import make_trino_event  # type: ignore[import-not-found]  # noqa: F401

    __all__.append("make_trino_event")
except ImportError:  # pragma: no cover - sibling not merged yet
    pass
