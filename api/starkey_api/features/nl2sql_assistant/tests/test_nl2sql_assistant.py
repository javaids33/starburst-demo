"""nl2sql_assistant unit tests: guard, validate-repair loop, 503 with no provider, history/feedback."""

from __future__ import annotations

import pytest

from starkey_api.features.llm_gateway.service import LLMService
from starkey_api.features.nl2sql_assistant.guard import extract_sql, guard
from starkey_api.testing.db import FakeDb, app_client
from starkey_api.testing.trino import FakeTrino

FEATURES = ["llm_gateway", "nl2sql_context", "nl2sql_assistant"]


class ScriptedLLM:
    """Stand-in `llm` service returning scripted texts in order."""

    def __init__(self, texts):
        self.texts = list(texts)
        self.calls = []

    async def complete(self, system="", messages=None, max_tokens=1024, json_mode=False, user=None):
        self.calls.append({"system": system, "messages": [dict(m) for m in messages or []], "user": user})
        text = self.texts.pop(0)
        return {"text": text, "input_tokens": 10, "output_tokens": 5, "latency_ms": 1}

    async def status(self):
        return {"provider": "stub", "configured": True}


class FakeContext:
    async def prompt(self, question, catalog=None, schema=None, budget_tokens=6000):
        return {"context": "TABLE iceberg.demo.t (a bigint, b varchar)", "tables": ["iceberg.demo.t"]}


def md(sql: str, note: str = "Counts rows.") -> str:
    return f"{note}\n```sql\n{sql}\n```"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("STARKEY_LLM_PROVIDER", raising=False)


async def _client(llm=None, trino=None, db=None):
    cm = app_client(FEATURES, user="alice", db=db or FakeDb(), trino=trino or FakeTrino())
    client = await cm.__aenter__()
    client.ctx.registry.register("service", "llm", llm) if llm is not None else None
    client.ctx.registry.register("service", "nl2sql_context", FakeContext())
    return cm, client


@pytest.mark.parametrize(
    "sql",
    ["SELECT 1", "WITH a AS (SELECT 1 x) SELECT * FROM a", "SELECT 1 UNION ALL SELECT 2",
     "SHOW TABLES FROM iceberg.demo", "DESCRIBE iceberg.demo.t", "EXPLAIN SELECT 1", "select * from t;"],
)
def test_guard_allows(sql):
    assert guard(sql).ok


@pytest.mark.parametrize(
    "sql",
    ["DROP TABLE t", "SELECT 1; SELECT 2", "SELECT 1; DROP TABLE t", "INSERT INTO t SELECT 1", "DELETE FROM t",
     "CREATE TABLE t AS SELECT 1", "CALL system.runtime.kill_query('x')", "EXPLAIN ANALYZE SELECT 1",
     "EXPLAIN (TYPE IO) DROP TABLE t", "USE iceberg.demo", ""],
)
def test_guard_rejects(sql):
    assert not guard(sql).ok


def test_extract_sql():
    sql, expl = extract_sql("Here you go.\n```sql\nSELECT 1\n```\nbye")
    assert sql == "SELECT 1" and "Here you go." in expl
    assert extract_sql("SELECT 2")[0] == "SELECT 2"


async def test_valid_sql_validated():
    llm = ScriptedLLM([md("SELECT a FROM iceberg.demo.t")])
    trino = FakeTrino()
    cm, c = await _client(llm, trino)
    try:
        r = await c.post(
            "/api/v1/nl2sql_assistant/ask", json={"question": "list a", "catalog": "iceberg", "schema": "demo"}
        )
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["validated"] is True and j["attempts"] == 1 and j["sql"] == "SELECT a FROM iceberg.demo.t"
        assert j["tables"] == ["iceberg.demo.t"] and j["provider"] == "stub" and j["explanation"] == "Counts rows."
        assert len(trino.calls) == 1
        call = trino.calls[0]
        assert call["sql"].startswith("EXPLAIN (TYPE VALIDATE) ") and call["user"] == "alice"
        assert "iceberg.demo.t" in llm.calls[0]["system"]
        assert c.ctx.db.calls("INSERT INTO nl2sql_assistant_history")
    finally:
        await cm.__aexit__(None, None, None)


@pytest.mark.parametrize("bad", ["DROP TABLE iceberg.demo.t", "SELECT 1; SELECT 2"])
async def test_unsafe_rejected_without_trino(bad):
    llm = ScriptedLLM([md(bad)])
    trino = FakeTrino()
    cm, c = await _client(llm, trino)
    try:
        r = await c.post("/api/v1/nl2sql_assistant/ask", json={"question": "do it"})
        j = r.json()
        assert r.status_code == 200 and j["validated"] is False and j["rejected"] is True and j["error"]
        assert j["attempts"] == 1 and trino.calls == []
    finally:
        await cm.__aexit__(None, None, None)


async def test_unknown_column_repaired():
    llm = ScriptedLLM([md("SELECT zzz FROM iceberg.demo.t"), md("SELECT a FROM iceberg.demo.t")])
    trino = FakeTrino().when(r"zzz", error="line 1:8: Column 'zzz' cannot be resolved")
    cm, c = await _client(llm, trino)
    try:
        r = await c.post("/api/v1/nl2sql_assistant/ask", json={"question": "zzz?"})
        j = r.json()
        assert j["validated"] is True and j["attempts"] == 2 and j["sql"] == "SELECT a FROM iceberg.demo.t"
        assert "Column 'zzz' cannot be resolved" in llm.calls[1]["messages"][-1]["content"]
        assert len(trino.calls) == 2
    finally:
        await cm.__aexit__(None, None, None)


async def test_repairs_capped_at_two():
    llm = ScriptedLLM([md("SELECT zzz FROM t")] * 5)
    trino = FakeTrino().when(r"zzz", error="Column 'zzz' cannot be resolved")
    cm, c = await _client(llm, trino)
    try:
        j = (await c.post("/api/v1/nl2sql_assistant/ask", json={"question": "q"})).json()
        assert j["validated"] is False and j["attempts"] == 3 and len(llm.calls) == 3 and "zzz" in j["error"]
    finally:
        await cm.__aexit__(None, None, None)


async def test_provider_none_503():
    cm = app_client(FEATURES, user="alice", db=FakeDb(), trino=FakeTrino())
    c = await cm.__aenter__()
    try:
        c.ctx.registry.register("service", "llm", LLMService(c.ctx.db))
        r = await c.post("/api/v1/nl2sql_assistant/ask", json={"question": "hi"})
        assert r.status_code == 503 and "STARKEY_LLM_PROVIDER" in r.json()["detail"]
        assert c.ctx.trino.calls == []
    finally:
        await cm.__aexit__(None, None, None)


async def test_stub_provider_end_to_end(monkeypatch):
    monkeypatch.setenv("STARKEY_LLM_PROVIDER", "stub")
    cm = app_client(FEATURES, user="alice", db=FakeDb(), trino=FakeTrino())
    c = await cm.__aenter__()
    try:
        c.ctx.registry.register("service", "llm", LLMService(c.ctx.db))
        r = await c.post("/api/v1/nl2sql_assistant/ask", json={"question": "select rows please"})
        j = r.json()
        assert r.status_code == 200 and j["sql"] == "SELECT 1" and j["validated"] is True and j["provider"] == "stub"
    finally:
        await cm.__aexit__(None, None, None)


async def test_feedback_and_history():
    db = FakeDb().when(r"SELECT user_name FROM nl2sql_assistant_history", [{"user_name": "alice"}])
    db.when(r"SELECT count\(\*\)", [{"count": 1}])
    db.when(r"FROM nl2sql_assistant_history\s+WHERE user_name = %s ORDER", [{"id": "x", "question": "q"}])
    cm, c = await _client(ScriptedLLM([]), db=db)
    try:
        r = await c.post("/api/v1/nl2sql_assistant/feedback", json={"id": "x", "value": 1})
        assert r.status_code == 200 and db.calls("UPDATE nl2sql_assistant_history")
        assert (await c.post("/api/v1/nl2sql_assistant/feedback", json={"id": "x", "value": 5})).status_code == 422
        h = (await c.get("/api/v1/nl2sql_assistant/history")).json()
        assert h["total"] == 1 and h["items"][0]["id"] == "x"
        assert (await c.get("/api/v1/nl2sql_assistant/history/")).status_code == 200
    finally:
        await cm.__aexit__(None, None, None)


async def test_feedback_other_users_answer_404():
    db = FakeDb().when(r"SELECT user_name FROM nl2sql_assistant_history", [{"user_name": "bob"}])
    cm, c = await _client(ScriptedLLM([]), db=db)
    try:
        assert (await c.post("/api/v1/nl2sql_assistant/feedback", json={"id": "x", "value": 1})).status_code == 404
    finally:
        await cm.__aexit__(None, None, None)
