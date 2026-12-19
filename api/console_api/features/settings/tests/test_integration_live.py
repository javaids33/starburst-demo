"""Live checks: real Postgres prefs round trip and SHOW SESSION on the shared Trino.

Needs the stack (Trino on :8080, Postgres via CONSOLE_TEST_DATABASE_URL). Run with -m integration.
The prefs table lives in a scratch schema created and dropped by temp_db.
"""

from __future__ import annotations

import os

import pytest

from console_api.core.trino import TrinoClient
from console_api.testing.db import app_client, temp_db

TRINO_URL = os.environ.get("CONSOLE_TEST_TRINO_URL", "http://localhost:8080")
DB_URL = os.environ.get("CONSOLE_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="CONSOLE_TEST_DATABASE_URL not set"),
]


async def test_prefs_round_trip_on_postgres():
    async with temp_db(["settings"], url=DB_URL) as db:
        async with app_client(["settings"], user="live_tester", db=db, trino=None) as c:
            first = await c.get("/api/v1/settings/prefs")
            put = await c.put(
                "/api/v1/settings/prefs",
                json={"theme": "dark", "default_schema": "demo", "editor_font_size": 16},
            )
            again = await c.get("/api/v1/settings/prefs")
    assert first.status_code == 200 and first.json()["prefs"]["theme"] == "system"
    assert put.status_code == 200, put.text
    prefs = again.json()["prefs"]
    assert prefs["theme"] == "dark"
    assert prefs["default_schema"] == "demo"
    assert prefs["editor_font_size"] == 16
    assert prefs["session_defaults"] == {}


async def test_session_properties_and_defaults_on_live_trino():
    client = TrinoClient(TRINO_URL)
    try:
        async with temp_db(["settings"], url=DB_URL) as db:
            async with app_client(["settings"], user="live_tester", db=db, trino=client) as c:
                listed = await c.get("/api/v1/settings/session-properties")
                put = await c.put(
                    "/api/v1/settings/prefs",
                    json={"session_defaults": {"query_max_run_time": "30m"}},
                )
                bad = await c.put(
                    "/api/v1/settings/prefs",
                    json={"session_defaults": {"no_such_property_xyz": "1"}},
                )
    finally:
        await client.aclose()
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] >= 100
    assert any(i["name"] == "query_max_run_time" for i in body["items"])
    assert put.status_code == 200, put.text
    assert bad.status_code == 400

    # the saved default is what the shell sends on every query, so SHOW SESSION reports it
    check = TrinoClient(TRINO_URL)
    try:
        res = await check.execute(
            "SHOW SESSION LIKE 'query_max_run_time'",
            user="live_tester",
            source="console-settings",
            session={"query_max_run_time": "30m"},
        )
    finally:
        await check.aclose()
    assert res.error is None
    assert [list(r)[:2] for r in res.rows] == [["query_max_run_time", "30m"]]
