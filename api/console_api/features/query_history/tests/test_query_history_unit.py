"""Unit tests for query_history with FakeDb (no Postgres, no Trino)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from console_api.testing.db import FakeDb, app_client

NOW = datetime.now(UTC)


def _db(**answers) -> FakeDb:
    db = FakeDb()
    db.when(r"GROUP BY 1 ORDER BY n DESC, source", [{"source": "console-ui", "n": 3}])
    db.when(r"GROUP BY 1 ORDER BY n DESC, user", [{"user": "alice", "n": 2}])
    db.when(
        r"AS sample_query_id",
        [
            {
                "error_code": "SYNTAX_ERROR",
                "error_type": "USER_ERROR",
                "n": 2,
                "sample_query_id": "q9",
                "sample_message": "line 1: nope",
            }
        ],
    )
    db.when(
        r"wall_s IS NOT NULL",
        [
            {
                "query_id": "q1",
                "user_name": "alice",
                "source": "console-ui",
                "state": "FINISHED",
                "wall_s": 9.5,
                "end_time": NOW,
                "sql": "select 1",
            }
        ],
    )
    db.when(r"GROUP BY state|GROUP BY 1\s*$", [{"state": "FINISHED", "n": 5}, {"state": "FAILED", "n": 2}])
    db.when(r"SELECT fingerprint, COALESCE", answers.get("own", [{"fingerprint": "fp1", "ts": NOW}]))
    db.when(
        r"WHERE fingerprint = %s",
        answers.get("similar", [{"query_id": "q0", "end_time": NOW, "wall_s": 1.0, "state": "FINISHED"}]),
    )
    return db


async def test_summary_shape_and_defaults():
    db = _db()
    async with app_client(["query_history"], db=db, user="alice") as client:
        r = await client.get("/api/v1/query_history/summary")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["counts_by_state"] == {"FINISHED": 5, "FAILED": 2}
    assert body["by_source"] == [{"source": "console-ui", "count": 3}]
    assert body["by_user"] == [{"user": "alice", "count": 2}]
    assert body["top_slowest"][0]["query_id"] == "q1"
    assert body["top_errors"] == [
        {
            "error_code": "SYNTAX_ERROR",
            "error_type": "USER_ERROR",
            "count": 2,
            "sample_query_id": "q9",
            "sample_message": "line 1: nope",
        }
    ]
    # internal rows excluded by default
    assert all("NOT internal" in sql for sql, _ in db.calls(r"FROM query_events"))


async def test_internal_true_drops_the_filter():
    db = _db()
    async with app_client(["query_history"], db=db, user="alice") as client:
        r = await client.get("/api/v1/query_history/summary?internal=true&env=dev")
    assert r.status_code == 200
    sqls = [sql for sql, _ in db.calls(r"FROM query_events")]
    assert sqls and all("NOT internal" not in s for s in sqls)
    assert all("env = %s" in s for s in sqls)


async def test_bad_since_is_400():
    async with app_client(["query_history"], db=_db(), user="alice") as client:
        r = await client.get("/api/v1/query_history/summary?since=yesterday-ish")
    assert r.status_code == 400


async def test_errors_top_limit_bounds():
    async with app_client(["query_history"], db=_db(), user="alice") as client:
        ok = await client.get("/api/v1/query_history/errors/top?since=7d&limit=5")
        bad = await client.get("/api/v1/query_history/errors/top?limit=0")
    assert ok.status_code == 200 and ok.json()["items"][0]["sample_query_id"] == "q9"
    assert bad.status_code == 422


async def test_similar_uses_fingerprint_and_excludes_self():
    db = _db()
    async with app_client(["query_history"], db=db, user="alice") as client:
        r = await client.get("/api/v1/query_history/similar/q1")
    assert r.status_code == 200
    assert r.json() == [{"query_id": "q0", "end_time": r.json()[0]["end_time"], "wall_s": 1.0, "state": "FINISHED"}]
    sql, args = db.calls(r"WHERE fingerprint = %s")[0]
    assert "query_id <> %s" in sql and args[0] == "fp1" and args[1] == "q1"


async def test_similar_404_and_null_fingerprint():
    async with app_client(["query_history"], db=_db(own=[]), user="alice") as client:
        missing = await client.get("/api/v1/query_history/similar/nope")
    assert missing.status_code == 404
    async with app_client(["query_history"], db=_db(own=[{"fingerprint": None, "ts": NOW}]), user="alice") as client:
        empty = await client.get("/api/v1/query_history/similar/q1")
    assert empty.status_code == 200 and empty.json() == []


@pytest.mark.parametrize("path", ["/summary", "/errors/top", "/similar/q1"])
async def test_endpoints_answer_without_identity_header(path):
    # auth_mode=header with no header falls back to 'anonymous' (dev); the route still answers.
    async with app_client(["query_history"], db=_db(), user=None) as client:
        r = await client.get("/api/v1/query_history" + path)
    assert r.status_code in (200, 404)


@pytest.mark.parametrize("path", ["/summary", "/errors/top"])
async def test_platform_traffic_excluded_by_default_and_toggle(path):
    db = _db()
    async with app_client(["query_history"], db=db, user="alice") as client:
        assert (await client.get(f"/api/v1/query_history{path}")).status_code == 200
        n = len(db.calls(r"FROM query_events"))
        assert n and all("console-%%" in s for s, _ in db.calls(r"FROM query_events"))
        r = await client.get(f"/api/v1/query_history{path}?exclude_platform=false")
        assert r.status_code == 200
    off = db.calls(r"FROM query_events")[n:]
    assert off and all("console-%%" not in s for s, _ in off)
