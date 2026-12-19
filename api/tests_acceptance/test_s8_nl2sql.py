"""S8.5 NL -> SQL prototypes (trino-smol-agent, trino-ai-functions-example) on Trino.

The nl2sql_* features turn a question into validated Trino SQL: llm_gateway (provider abstraction + rate limit),
nl2sql_context (schema/popularity/join context built from live metadata), nl2sql_assistant (ask -> SQL ->
EXPLAIN-validated -> history/feedback) and nl2sql_eval (gold-SQL accuracy harness).

The live stack has no LLM provider (CONSOLE_LLM_PROVIDER=none; ollama needs `--profile ai`, anthropic needs a key),
so the model-dependent tests degrade as follows and say so in the evidence:
  * context building, status, graceful degradation and the eval harness mechanics always run for real;
  * the end-to-end "question -> correct rows" test runs only when a provider is configured, else it is skipped.
"""

from __future__ import annotations

import httpx
import pytest

SCHEMA = "accept_s8_nl"
TABLE = f"iceberg.{SCHEMA}.accept_s8_sales"


def _tolerant(fn):
    def call():
        try:
            return fn()
        except httpx.TransportError:
            return None
    return call


@pytest.fixture
def sales(trino):
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    trino(f"CREATE OR REPLACE TABLE {TABLE} AS SELECT * FROM (VALUES "
          "('EU', DATE '2026-01-01', 10.0), ('EU', DATE '2026-01-02', 20.0), ('US', DATE '2026-01-01', 5.0)) "
          "t(sales_region, sale_date, revenue_usd)")
    trino(f"COMMENT ON TABLE {TABLE} IS 'Daily revenue per sales region (acceptance S8.5)'")
    trino(f"COMMENT ON COLUMN {TABLE}.revenue_usd IS 'Revenue in US dollars'")
    return TABLE


def test_llm_gateway_status_and_graceful_degradation(api, evidence):
    ev = evidence("S8.5")
    st = api.json_ok("GET", "/api/v1/llm_gateway/status")
    ev.data("llm_status", st)
    assert st["provider"] in ("none", "stub", "ollama", "anthropic") and st["daily_limit"] > 0
    ask = api.post("/api/v1/nl2sql_assistant/ask", json={"question": "how many customers are there?"})
    done = api.post("/api/v1/llm_gateway/complete", json={"prompt": "hi"})
    denied = api.post("/api/v1/llm_gateway/complete", user="accept_s8_nobody", json={"prompt": "hi"})
    assert denied.status_code in (401, 403), denied.status_code  # raw completions are admin only
    if st["configured"]:
        assert done.status_code == 200 and done.json()["text"] is not None
        ev.step(f"provider {st['provider']}/{st['model']} configured; admin completion ok")
    else:
        # no provider: a clear, actionable 503, never a 500 or a hang
        for r in (ask, done):
            assert r.status_code == 503 and "CONSOLE_LLM_PROVIDER" in r.json()["detail"], (r.status_code, r.text)
        ev.step("no LLM provider: assistant and gateway answer 503 with setup instructions")


def test_nl2sql_context_contains_relevant_tables_columns_comments_within_budget(api, trino, evidence, sales):
    ev = evidence("S8.5")
    refreshed = api.json_ok("POST", "/api/v1/nl2sql_context/refresh")
    ev.data("refresh", {k: refreshed[k] for k in ("tables", "joins")})
    assert refreshed["tables"] > 0

    ctx = api.json_ok("GET", "/api/v1/nl2sql_context/prompt", params={
        "question": "what is the total revenue per sales region", "catalog": "iceberg", "schema": SCHEMA,
        "budget_tokens": 1500})
    ev.data("context", ctx["context"])
    assert TABLE in ctx["tables"], ctx["tables"]
    text = ctx["context"]
    for needle in (TABLE, "sales_region", "sale_date", "revenue_usd"):
        assert needle in text, (needle, text[:600])
    assert "Daily revenue per sales region" in text or "Revenue in US dollars" in text, "comments missing"
    assert len(text) <= 1500 * 4, f"context {len(text)} chars exceeds 4 chars/token budget"
    ev.step(f"context for the question names {len(ctx['tables'])} table(s), first {ctx['tables'][0]}; {len(text)} chars")

    # relevance: an unrelated question ranks the revenue table lower than a matching one
    other = api.json_ok("GET", "/api/v1/nl2sql_context/prompt", params={
        "question": "list nation names and regions", "budget_tokens": 1500})
    assert other["tables"] and other["tables"][0] != TABLE
    tight = api.json_ok("GET", "/api/v1/nl2sql_context/prompt", params={
        "question": "revenue per sales region", "catalog": "iceberg", "schema": SCHEMA, "budget_tokens": 80})
    assert len(tight["context"]) <= 80 * 4 + 200  # budget respected (small slack for header)

    # non-admins cannot trigger a refresh
    assert api.post("/api/v1/nl2sql_context/refresh", user="accept_s8_nobody").status_code in (401, 403)


def test_nl2sql_ask_end_to_end_returns_validated_sql_that_answers_the_question(api, trino, evidence, sales):
    ev = evidence("S8.5")
    st = api.json_ok("GET", "/api/v1/llm_gateway/status")
    if not st["configured"]:
        pytest.skip("S8.5 end-to-end needs an LLM: set CONSOLE_LLM_PROVIDER (ollama via `--profile ai`, anthropic "
                    "with a key, or stub). Not configured on this stack, see "
                    "test_llm_gateway_status_and_graceful_degradation")
    api.json_ok("POST", "/api/v1/nl2sql_context/refresh")
    ans = api.json_ok("POST", "/api/v1/nl2sql_assistant/ask", json={
        "question": "What is the total revenue_usd for the EU sales region?", "catalog": "iceberg", "schema": SCHEMA})
    ev.data("answer", ans)
    assert ans["validated"] is True and ans["sql"], ans
    assert TABLE.split(".", 1)[1] in " ".join(ans["tables"]) or "accept_s8_sales" in ans["sql"]
    rows = trino(ans["sql"])["rows"]
    if st["provider"] == "stub":
        ev.step("stub provider: pipeline verified, answer correctness not asserted")
    else:
        assert float(rows[0][0]) == pytest.approx(30.0), (ans["sql"], rows)
        ev.step(f"generated SQL {ans['sql']!r} returned {rows}")
    hist = api.json_ok("GET", "/api/v1/nl2sql_assistant/history")
    assert any(h["id"] == ans["id"] for h in hist["items"])
    fb = api.json_ok("POST", "/api/v1/nl2sql_assistant/feedback", json={"id": ans["id"], "value": 1})
    assert fb["value"] == 1


def test_nl2sql_eval_harness_scores_the_assistant_against_gold_sql(api, wait_until, evidence):
    ev = evidence("S8.5")
    cases = api.json_ok("GET", "/api/v1/nl2sql_eval/cases")
    assert cases["total"] >= 10 and all(c["gold_sql"] and c["question"] for c in cases["items"])
    pick = [c["id"] for c in cases["items"][:3]]
    st = api.json_ok("GET", "/api/v1/nl2sql_eval/status")
    if not st["configured"]:
        # no provider: the harness refuses up front with setup instructions instead of recording a 0% run
        r = api.post("/api/v1/nl2sql_eval/runs", json={"case_ids": pick})
        assert r.status_code == 409 and "CONSOLE_LLM_PROVIDER" in r.json()["detail"], (r.status_code, r.text)
        ev.step(f"no provider: POST /runs -> 409 {r.json()['detail'][:120]}")
        listed = api.json_ok("GET", "/api/v1/nl2sql_eval/runs")
        assert isinstance(listed["items"], list)
        assert api.get("/api/v1/nl2sql_eval/runs", user="accept_s8_nobody").status_code in (401, 403)
        return
    run = api.json_ok("POST", "/api/v1/nl2sql_eval/runs", json={"case_ids": pick})
    assert run["total"] == 3

    def done():
        r = api.json_ok("GET", f"/api/v1/nl2sql_eval/runs/{run['id']}")
        return r if r["state"] != "running" else None

    final = wait_until(_tolerant(done), timeout=240, interval=3, desc="the eval run to finish")
    ev.data("eval_run", {k: final[k] for k in ("provider", "model", "state", "accuracy", "validated_rate", "total")})
    assert final["state"] == "succeeded" and len(final["results"]) == 3
    assert {r["case_id"] for r in final["results"]} == set(pick)
    assert final["validated_rate"] > 0, final
    ev.step(f"eval accuracy={final['accuracy']} validated_rate={final['validated_rate']} on {st['provider']}")
    listed = api.json_ok("GET", "/api/v1/nl2sql_eval/runs")
    assert any(r["id"] == run["id"] for r in listed["items"])
    assert api.get("/api/v1/nl2sql_eval/runs", user="accept_s8_nobody").status_code in (401, 403)
