"""query_history against real Postgres (core query_events). Skipped unless CONSOLE_TEST_DATABASE_URL is set."""

from __future__ import annotations

import time

import pytest

from console_api.core.sqlnorm import fingerprint
from console_api.testing.db import app_client

pytestmark = pytest.mark.pg_features()

N_ROWS = 100_000

SEED = f"""
INSERT INTO query_events (query_id, state, user_name, source, sql, fingerprint, end_time, create_time, wall_s,
                          cpu_s, error_code, error_type, failure_message, internal, env, completed_seq)
SELECT 'q' || i,
       CASE WHEN i % 10 = 0 THEN 'FAILED' ELSE 'FINISHED' END,
       'user' || (i % 5),
       'console-ui',
       CASE WHEN i % 7 = 0 THEN 'select * from nation where n_nationkey = ' || i
            ELSE 'select ' || i || ' from orders' END,
       'fp' || (i % 50),
       now() - (i || ' seconds')::interval,
       now() - (i || ' seconds')::interval - interval '1 second',
       (i % 100) / 10.0,
       1.0,
       CASE WHEN i % 10 = 0 THEN 'SYNTAX_ERROR' END,
       CASE WHEN i % 10 = 0 THEN 'USER_ERROR' END,
       CASE WHEN i % 10 = 0 THEN 'line 1: boom' END,
       i % 20 = 0,
       'dev',
       i
FROM generate_series(1, {N_ROWS}) AS i
"""


@pytest.fixture
async def seeded(pg_db):
    await pg_db.execute(SEED)
    return pg_db


async def test_summary_and_errors_on_real_rows(seeded):
    async with app_client(["query_history"], db=seeded, user="alice") as client:
        r = await client.get("/api/v1/query_history/summary?since=30d")
        body = r.json()
        assert r.status_code == 200
        # internal rows (i % 20 = 0) are excluded: 95_000 visible rows
        assert sum(body["counts_by_state"].values()) == N_ROWS - N_ROWS // 20
        assert body["counts_by_state"]["FAILED"] > 0
        assert len(body["top_slowest"]) == 10
        assert body["top_slowest"][0]["wall_s"] >= body["top_slowest"][-1]["wall_s"]
        errs = (await client.get("/api/v1/query_history/errors/top?since=30d")).json()["items"]
        assert errs and errs[0]["error_code"] == "SYNTAX_ERROR" and errs[0]["sample_query_id"]
        inc = await client.get("/api/v1/query_history/summary?since=30d&internal=true")
        assert sum(inc.json()["counts_by_state"].values()) == N_ROWS


async def test_list_newest_first_paging_and_filters(seeded):
    async with app_client(["query_history"], db=seeded, user="alice") as client:
        first = (await client.get("/api/v1/query_events?limit=50")).json()
        second = (await client.get("/api/v1/query_events?limit=50&offset=50")).json()
        assert len(first["items"]) == 50 and first["total"] == N_ROWS - N_ROWS // 20
        ids1 = [i["query_id"] for i in first["items"]]
        ids2 = [i["query_id"] for i in second["items"]]
        assert not set(ids1) & set(ids2)
        ends = [i["end_time"] for i in first["items"]]
        assert ends == sorted(ends, reverse=True)
        failed = (await client.get("/api/v1/query_events?state=FAILED&q=nation&limit=500")).json()
        assert failed["items"] and all(i["state"] == "FAILED" and "nation" in i["sql"] for i in failed["items"])


async def test_similar_ignores_literals(seeded):
    a = "SELECT * FROM nation WHERE n_nationkey = 1 AND n_name = 'FRANCE'"
    b = "SELECT * FROM nation WHERE n_nationkey = 2 AND n_name = 'PERU'"
    assert fingerprint(a) == fingerprint(b)
    fp = fingerprint(a)
    await seeded.execute(
        "INSERT INTO query_events (query_id, state, fingerprint, end_time, create_time, wall_s, internal, sql) "
        "VALUES ('lit_a', 'FINISHED', %s, now() - interval '5 minutes', now(), 1.5, false, %s), "
        "('lit_b', 'FINISHED', %s, now() - interval '1 minute', now(), 2.5, false, %s)",
        fp,
        a,
        fp,
        b,
    )
    async with app_client(["query_history"], db=seeded, user="alice") as client:
        r = await client.get("/api/v1/query_history/similar/lit_b")
    assert r.status_code == 200
    ids = [row["query_id"] for row in r.json()]
    assert ids == ["lit_a"]


async def test_reads_stay_fast_on_100k_rows(seeded):
    async with app_client(["query_history"], db=seeded, user="alice") as client:
        t0 = time.perf_counter()
        r1 = await client.get("/api/v1/query_history/summary?since=30d")
        t1 = time.perf_counter()
        r2 = await client.get("/api/v1/query_history/similar/q7")
        t2 = time.perf_counter()
    assert r1.status_code == 200 and r2.status_code == 200
    print(f"summary {t1 - t0:.3f}s similar {t2 - t1:.3f}s over {N_ROWS} rows")
    assert t1 - t0 < 1.0
    assert t2 - t1 < 1.0
