"""nl2sql_eval against real Postgres: migrations apply, 30 cases are seeded, results reference runs and cases.

Needs STARKEY_TEST_DATABASE_URL (e.g. postgresql://starkey:starkey@localhost:5433/starkey); skipped otherwise.
"""

from __future__ import annotations

import pytest


@pytest.mark.pg_features("nl2sql_eval")
@pytest.mark.asyncio
async def test_seed_and_result_rows(pg_db):
    assert await pg_db.fetchval("SELECT count(*) FROM nl2sql_eval_cases") == 30
    rows = await pg_db.fetch("SELECT DISTINCT catalog, schema FROM nl2sql_eval_cases")
    assert [(r["catalog"], r["schema"]) for r in rows] == [("tpch", "tiny")]

    await pg_db.execute(
        "INSERT INTO nl2sql_eval_runs (id, run_as, state, total) VALUES ('pgtest-run', 'root', 'running', 30)"
    )
    await pg_db.execute(
        "INSERT INTO nl2sql_eval_results (run_id, case_id, generated_sql, validated, match, error, latency_ms) "
        "VALUES ('pgtest-run', 'tpch-01', 'SELECT 1', true, true, NULL, 12)"
    )
    got = await pg_db.fetchrow("SELECT validated, match FROM nl2sql_eval_results WHERE run_id = 'pgtest-run'")
    assert got["validated"] is True and got["match"] is True


@pytest.mark.pg_features("nl2sql_eval")
@pytest.mark.asyncio
async def test_case_selection_query_shape(pg_db):
    # same statement the router uses for POST /runs with case_ids
    rows = await pg_db.fetch(
        "SELECT id, question, gold_sql, catalog, schema FROM nl2sql_eval_cases WHERE id = ANY(%s) ORDER BY id",
        ["tpch-02", "tpch-01"],
    )
    assert [r["id"] for r in rows] == ["tpch-01", "tpch-02"]
