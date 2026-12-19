"""Live check: every seed gold query runs on tpch.tiny through the real Trino client.

Skipped unless Trino answers at CONSOLE_TEST_TRINO_URL (default http://localhost:8080).
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from console_api.features.nl2sql_eval.cases import CASES
from console_api.features.nl2sql_eval.evaluate import results_match, run_read_only

TRINO_URL = os.environ.get("CONSOLE_TEST_TRINO_URL", "http://localhost:8080")


def _trino_up() -> bool:
    import socket
    from urllib.parse import urlparse

    u = urlparse(TRINO_URL)
    try:
        with socket.create_connection((u.hostname or "localhost", u.port or 8080), timeout=0.5):
            return True
    except OSError:
        return False


@pytest.mark.skipif(not _trino_up(), reason=f"Trino not reachable at {TRINO_URL}")
@pytest.mark.asyncio
async def test_all_thirty_gold_queries_run_on_tpch_tiny():
    from console_api.core.trino import TrinoClient

    client = TrinoClient(TRINO_URL)
    ctx = SimpleNamespace(trino=client)
    try:
        failures = []
        for i, (question, gold) in enumerate(CASES, start=1):
            res, err = await run_read_only(ctx, gold, user="console", catalog="tpch", schema="tiny")
            if err is not None:
                failures.append(f"tpch-{i:02d}: {err}")
                continue
            # a query compared with itself (reversed rows) must match: order-insensitive comparison
            assert results_match(res.columns, res.rows, res.columns, list(reversed(res.rows))), question
        assert not failures, failures
    finally:
        await client.aclose()
