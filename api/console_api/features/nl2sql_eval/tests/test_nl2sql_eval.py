"""nl2sql_eval unit tests: comparison rules, read-only guard, scoring with a mock assistant, HTTP API, seed data.

The live check that all 30 gold queries run on tpch.tiny is in test_tpch_live.py (skipped without Trino).
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import json

import pytest

from console_api.core.trino import Column, QueryResult, TrinoError
from console_api.features.nl2sql_eval import cases as seed
from console_api.features.nl2sql_eval.evaluate import (
    execute_run,
    read_only_check,
    results_match,
    score_case,
    values_equal,
)
from console_api.testing.db import FakeDb, app_client, assert_run_finished_once, make_ctx

eval_router = importlib.import_module("console_api.features.nl2sql_eval.router")

FEATURES = ["llm_gateway", "nl2sql_context", "nl2sql_assistant", "nl2sql_eval"]
COLS = [Column("a", "bigint"), Column("b", "varchar")]


# ---------------------------------------------------------------- comparison


def test_order_insensitive_match():
    gold = [[1, "x"], [2, "y"], [3, "z"]]
    gen = [[3, "z"], [1, "x"], [2, "y"]]
    assert results_match(COLS, gold, COLS, gen)


def test_column_aliases_are_ignored():
    gen_cols = [Column("total_customers", "bigint"), Column("label", "varchar")]
    assert results_match(COLS, [[1, "x"]], gen_cols, [[1, "x"]])


def test_float_noise_within_tolerance_matches():
    gold_cols = [Column("v", "double")]
    assert results_match(gold_cols, [[1.0]], gold_cols, [[1.0 + 1e-9]])
    assert results_match(gold_cols, [[0.0]], gold_cols, [[5e-7]])


def test_float_difference_beyond_tolerance_fails():
    gold_cols = [Column("v", "double")]
    assert not results_match(gold_cols, [[1.0]], gold_cols, [[1.0001]])


def test_decimal_strings_compare_numerically():
    cols = [Column("v", "decimal(12,2)")]
    assert results_match(cols, [["10.50"]], cols, [["10.5"]])
    assert results_match(cols, [["10.50"]], [Column("v", "double")], [[10.5]])


def test_row_and_column_count_must_match():
    assert not results_match(COLS, [[1, "x"]], COLS, [[1, "x"], [1, "x"]])
    assert not results_match(COLS, [[1, "x"]], COLS[:1], [[1]])


def test_duplicate_rows_are_counted_as_multiset():
    assert not results_match(COLS, [[1, "x"], [1, "x"]], COLS, [[1, "x"], [2, "y"]])


def test_nulls_and_strings():
    assert values_equal(None, None, False)
    assert not values_equal(None, 0, True)
    assert not values_equal("a", "b", False)
    assert values_equal("1", 1.0, True)
    assert not values_equal("1", 1.0, False)


# ---------------------------------------------------------------- read-only guard


@pytest.mark.parametrize(
    "sql",
    ["SELECT 1", "select * from tpch.tiny.nation;", "WITH x AS (SELECT 1 a) SELECT a FROM x",
     "SELECT 1 UNION ALL SELECT 2"],
)
def test_read_only_allows_single_queries(sql):
    assert read_only_check(sql)[1] is None


@pytest.mark.parametrize(
    "sql",
    ["", None, "DROP TABLE tpch.tiny.nation", "SELECT 1; DELETE FROM x", "INSERT INTO t VALUES (1)",
     "SHOW TABLES FROM tpch.tiny", "not sql at all ((("],
)
def test_read_only_rejects_everything_else(sql):
    assert read_only_check(sql)[1] is not None


# ---------------------------------------------------------------- scoring with a mock assistant


class EchoTrino:
    """Deterministic fake: the same SQL text always returns the same rows; different text returns other rows."""

    def __init__(self):
        self.calls = []

    async def execute(self, sql, **kw):
        self.calls.append({"sql": sql, **kw})
        digest = int(hashlib.sha256(sql.encode()).hexdigest()[:8], 16)
        return QueryResult(query_id="q", state="FINISHED", columns=[Column("v", "bigint")],
                           rows=[[digest % 1000]], stats={})


class ErrorTrino(EchoTrino):
    async def execute(self, sql, **kw):
        if "bad" in sql:
            return QueryResult(query_id="q", state="FAILED", error=TrinoError("Column 'x' cannot be resolved"))
        return await super().execute(sql, **kw)


def _case(i=1, gold="SELECT 1 AS v", question="q?"):
    return {"id": f"c{i}", "question": question, "gold_sql": gold, "catalog": "tpch", "schema": "tiny"}


def _gold_asker(cases_by_question):
    async def asker(ctx, question, catalog, schema, user):
        return {"sql": cases_by_question[question]["gold_sql"], "validated": True, "provider": "mock",
                "latency_ms": 7}
    return asker


@pytest.mark.asyncio
async def test_mock_assistant_returning_gold_scores_100_percent():
    cases = [_case(i, gold=f"SELECT {i} AS v FROM tpch.tiny.nation", question=f"question {i}") for i in range(1, 31)]
    by_q = {c["question"]: c for c in cases}
    db = FakeDb()
    ctx = make_ctx(db=db, trino=EchoTrino())
    await db.execute("INSERT INTO nl2sql_eval_runs (id, run_as, state, total) VALUES ('r1', 'alice', 'running', 30)")
    out = await execute_run(ctx, "r1", run_as="alice", asker=_gold_asker(by_q), cases=cases)
    assert out["state"] == "succeeded"
    assert all(r["match"] and r["validated"] for r in out["results"])
    upd = db.calls(r"UPDATE nl2sql_eval_runs SET .*accuracy")[0][1]
    assert 1.0 in upd  # accuracy
    assert assert_run_finished_once(ctx.bus, "r1")["state"] == "succeeded"


@pytest.mark.asyncio
async def test_wrong_sql_scores_mismatch_and_bad_sql_is_an_error():
    cases = [_case(1, question="right"), _case(2, question="wrong"), _case(3, question="bad")]
    answers = {"right": "SELECT 1 AS v", "wrong": "SELECT 2 AS v", "bad": "SELECT bad FROM nowhere"}

    async def asker(ctx, question, catalog, schema, user):
        return {"sql": answers[question], "validated": question != "bad", "provider": "mock", "latency_ms": 3}

    ctx = make_ctx(trino=ErrorTrino())
    rows = [await score_case(ctx, c, asker, "alice") for c in cases]
    assert [r["match"] for r in rows] == [True, False, False]
    assert rows[1]["error"] == "result differs from gold"
    assert rows[2]["error"] and "cannot be resolved" in rows[2]["error"]


@pytest.mark.asyncio
async def test_assistant_exception_is_recorded_per_case():
    async def asker(ctx, question, catalog, schema, user):
        raise RuntimeError("llm down")

    ctx = make_ctx(trino=EchoTrino())
    r = await score_case(ctx, _case(), asker, "alice")
    assert r["match"] is False and "llm down" in r["error"]


@pytest.mark.asyncio
async def test_generated_sql_runs_read_only_with_limit_and_source():
    trino = EchoTrino()
    ctx = make_ctx(trino=trino)

    async def asker(ctx_, question, catalog, schema, user):
        return {"sql": "SELECT 1 AS v", "validated": True, "provider": "p", "latency_ms": 1}

    await score_case(ctx, _case(), asker, "alice")
    gen_calls = [c for c in trino.calls if "nl2sql_eval_q" in c["sql"]]
    assert gen_calls and all("LIMIT 1000" in c["sql"] for c in gen_calls)
    assert all(c["source"] == "console-nl2sql_eval" and c["user"] == "alice" for c in trino.calls)


# ---------------------------------------------------------------- seed data


def test_thirty_seed_cases_are_on_tpch_tiny():
    assert len(seed.CASES) == 30
    assert seed.CATALOG == "tpch" and seed.SCHEMA == "tiny"
    for _, gold in seed.CASES:
        assert "tpch.tiny." in gold
        assert read_only_check(gold)[1] is None


def test_migration_seeds_the_same_cases():
    from pathlib import Path

    text = (Path(seed.__file__).parent / "migrations" / "001_eval.sql").read_text(encoding="utf-8")
    for i, (question, gold) in enumerate(seed.CASES, start=1):
        assert f"('tpch-{i:02d}', $q$" in text
        assert f"$q${gold}$q$" in text and f"$q${question}$q$" in text


# ---------------------------------------------------------------- HTTP API


def _api_db():
    db = FakeDb()
    db.when(r"FROM nl2sql_eval_cases ORDER BY id$", [
        {"id": f"tpch-{i:02d}", "question": q, "gold_sql": g, "catalog": "tpch", "schema": "tiny"}
        for i, (q, g) in enumerate(seed.CASES, start=1)
    ])
    db.when(r"SELECT count\(\*\) FROM nl2sql_eval_runs", [{"count": 1}])
    return db


@pytest.mark.asyncio
async def test_non_admin_is_forbidden():
    async with app_client(FEATURES, db=_api_db(), user="alice", admins="root", trino=EchoTrino()) as c:
        assert (await c.get("/api/v1/nl2sql_eval/cases")).status_code == 403
        assert (await c.post("/api/v1/nl2sql_eval/runs", json={})).status_code == 403


@pytest.mark.asyncio
async def test_admin_lists_cases_and_starts_a_background_run():
    db = _api_db()
    db.when(r"SELECT id, provider, model, run_as", [])
    eval_router.set_asker(_gold_asker({q: {"gold_sql": g} for q, g in seed.CASES}))
    try:
        async with app_client(FEATURES, db=db, user="root", admins="root", trino=EchoTrino()) as c:
            cases = await c.get("/api/v1/nl2sql_eval/cases")
            assert cases.status_code == 200 and cases.json()["total"] == 30
            r = await c.post("/api/v1/nl2sql_eval/runs", json={})
            assert r.status_code == 202
            body = r.json()
            assert body["state"] == "running" and body["total"] == 30
            assert db.calls(r"INSERT INTO nl2sql_eval_runs")[0][1][1] == "root"
            # background work finishes after the response; wait for it
            await asyncio.gather(*list(eval_router._TASKS))
            assert len(db.calls(r"INSERT INTO nl2sql_eval_results")) == 30
            assert all(p[4] is True for p in [c[1] for c in db.calls(r"INSERT INTO nl2sql_eval_results")])
            assert_run_finished_once(c.ctx.bus, body["id"])
    finally:
        eval_router.set_asker(None)


@pytest.mark.asyncio
async def test_get_run_404_and_run_detail_shape():
    db = _api_db()
    db.when(r"FROM nl2sql_eval_runs WHERE id", lambda sql, args: [] if args[0] == "missing" else [
        {"id": "r9", "state": "succeeded", "total": 30, "accuracy": 0.5}])
    db.when(r"FROM nl2sql_eval_results r JOIN", [{"case_id": "tpch-01", "match": True}])
    async with app_client(FEATURES, db=db, user="root", admins="root", trino=EchoTrino()) as c:
        assert (await c.get("/api/v1/nl2sql_eval/runs/missing")).status_code == 404
        got = (await c.get("/api/v1/nl2sql_eval/runs/r9")).json()
        assert got["id"] == "r9" and got["results"][0]["case_id"] == "tpch-01"
        listing = (await c.get("/api/v1/nl2sql_eval/runs")).json()
        assert set(listing) == {"items", "total"}
        json.dumps(got, default=str)


@pytest.mark.asyncio
async def test_empty_case_selection_is_rejected():
    db = FakeDb()
    async with app_client(FEATURES, db=db, user="root", admins="root", trino=EchoTrino()) as c:
        r = await c.post("/api/v1/nl2sql_eval/runs", json={"case_ids": ["nope"]})
        assert r.status_code == 400



class _NoLlm:
    async def status(self):
        return {"configured": False, "provider": "none", "model": None, "message": "No LLM provider configured."}


@pytest.mark.asyncio
async def test_start_run_refused_without_provider():
    db = _api_db()
    async with app_client(FEATURES, db=db, user="root", admins="root", trino=EchoTrino()) as c:
        c.ctx.registry.register("service", "llm", _NoLlm())
        r = await c.post("/api/v1/nl2sql_eval/runs", json={})
        assert r.status_code == 409 and "No LLM provider" in r.json()["detail"]
        assert not db.calls(r"INSERT INTO nl2sql_eval_runs")
        st = (await c.get("/api/v1/nl2sql_eval/status")).json()
        assert st["configured"] is False and st["provider"] == "none"


@pytest.mark.asyncio
async def test_run_where_assistant_never_answers_is_skipped_without_accuracy():
    async def asker(ctx, question, catalog, schema, user):
        raise RuntimeError("No LLM provider configured")

    db = FakeDb()
    ctx = make_ctx(db=db, trino=EchoTrino())
    await db.execute("INSERT INTO nl2sql_eval_runs (id, run_as, state, total) VALUES ('r2', 'alice', 'running', 2)")
    out = await execute_run(ctx, "r2", run_as="alice", asker=asker, cases=[_case(1), _case(2)])
    assert out["state"] == "failed" and "No LLM provider" in out["error"]
    assert not db.calls(r"UPDATE nl2sql_eval_runs SET .*accuracy")
    assert assert_run_finished_once(ctx.bus, "r2")["state"] == "failed"
