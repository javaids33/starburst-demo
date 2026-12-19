"""Unit tests for gov_ai_fill: heuristics, LLM validation, sampling gate, manual tags untouched, API."""

from __future__ import annotations

import json

import pytest

from console_api.features.gov_ai_fill.service import AiFillService, heuristic_columns, parse_llm_json
from console_api.testing import FakeDb, FakeTrino, app_client, make_ctx

T = "iceberg.demo.users"


class FakeTags:
    def __init__(self, tags=None, effective=None):
        self.suggestions: list[tuple] = []
        self.tags = tags or {}  # fqn -> [{"key":..}]
        self.effective = effective or {}

    async def effective_tags(self, fqn):
        return self.effective

    async def get_tags(self, fqn):
        return self.tags.get(fqn, [])

    async def add_suggestion(self, fqn, field, value, source, confidence=None, rationale=None):
        self.suggestions.append((fqn, field, value, source, confidence))
        return len(self.suggestions)


class FakeLlm:
    def __init__(self, text="", configured=True):
        self.text, self.configured, self.prompts = text, configured, []

    async def status(self):
        return {"provider": "stub", "configured": self.configured, "message": None}

    async def complete(self, system="", messages=None, max_tokens=1024, json_mode=False, user=None):
        self.prompts.append(messages[0]["content"])
        return {"text": self.text, "input_tokens": 10, "output_tokens": 5, "latency_ms": 1}


def _ctx(cols, tags=None, llm=None, sampling=False, comment=None, trino=None):
    db = FakeDb()
    db.when(r"FROM gov_inventory_objects WHERE fqn", [{"fqn": T, "trino_comment": comment}])
    db.when(r"level = 'column'", [{"column_name": c, "data_type": "varchar", "trino_comment": None} for c in cols])
    db.when(r"FROM gov_ai_fill_settings", [{"sampling": sampling, "max_tables_per_run": 20}])
    ctx = make_ctx(db=db, trino=trino or FakeTrino())
    ctx.registry.register("service", "gov_tags", tags or FakeTags())
    if llm:
        ctx.registry.register("service", "llm", llm)
    return ctx, db


def test_heuristics_and_parse():
    cols = ["id", "Email", "user_ssn", "phone_number", "birth_date", "iban", "ip_address", "name"]
    assert heuristic_columns(cols) == ["Email", "user_ssn", "phone_number", "birth_date", "iban", "ip_address"]
    with pytest.raises(ValueError):
        parse_llm_json("nope")
    with pytest.raises(ValueError):
        parse_llm_json(json.dumps({"sensitivity": "top-secret"}))
    ok = parse_llm_json('```json\n{"description":"d","domain":"Sales Ops","sensitivity":"PII"}\n```')
    assert ok.sensitivity == "pii" and ok.domain == "sales-ops"


async def test_no_llm_heuristics_only():
    tags = FakeTags()
    ctx, db = _ctx(["id", "email", "ssn", "total"], tags)
    out = await AiFillService(ctx).generate(T, "alice")
    assert out["provider"] == "heuristics" and out["ok"]
    assert {(s[0], s[1], s[2], s[3], s[4]) for s in tags.suggestions} == {
        (f"{T}.email", "sensitivity", "pii", "ai", 0.6), (f"{T}.ssn", "sensitivity", "pii", "ai", 0.6)}
    assert db.calls("INSERT INTO gov_ai_fill_runs")


async def test_stub_valid_json_gives_ai_suggestions():
    tags = FakeTags()
    llm = FakeLlm(json.dumps({"description": "Users", "domain": "crm", "sensitivity": "pii",
                              "column_sensitivity": {"nick": "restricted", "ghost": "pii"}, "confidence": 0.8}))
    ctx, _ = _ctx(["id", "nick"], tags, llm)
    out = await AiFillService(ctx).generate(T)
    got = {(s[0], s[1], s[2]) for s in tags.suggestions}
    assert got == {(T, "description", "Users"), (T, "domain", "crm"), (T, "sensitivity", "pii"),
                   (f"{T}.nick", "sensitivity", "restricted")}
    assert all(s[3] == "ai" for s in tags.suggestions) and out["ok"]


async def test_invalid_json_discarded():
    tags = FakeTags()
    ctx, db = _ctx(["id", "total"], tags, FakeLlm("not json {"))
    out = await AiFillService(ctx).generate(T)
    assert tags.suggestions == [] and out["ok"] is False and "invalid LLM output" in out["error"]
    assert db.calls("INSERT INTO gov_ai_fill_runs")[0][1][2] is False


async def test_existing_manual_values_not_suggested():
    tags = FakeTags(tags={f"{T}.nick": [{"key": "sensitivity"}]},
                    effective={"sensitivity": {"value": "public", "source": "manual"}, "domain": {"value": "x"}})
    llm = FakeLlm(json.dumps({"description": "D", "domain": "crm", "sensitivity": "pii",
                              "column_sensitivity": {"nick": "pii"}}))
    ctx, _ = _ctx(["nick"], tags, llm, comment="has comment")
    await AiFillService(ctx).generate(T)
    assert tags.suggestions == []


async def test_samples_only_when_allowed_and_no_sensitivity():
    ok = json.dumps({"sensitivity": "internal"})
    for sampling, effective, expect in [(False, {}, 0), (True, {}, 1), (True, {"sensitivity": {"value": "pii"}}, 0)]:
        trino = FakeTrino().when(r"SELECT \* FROM", rows=[["a@b.c"]])
        llm = FakeLlm(ok)
        ctx, _ = _ctx(["id"], FakeTags(effective=effective), llm, sampling=sampling, trino=trino)
        await AiFillService(ctx).generate(T)
        assert len([c for c in trino.calls if "SELECT *" in c["sql"]]) == expect
        assert ("sample rows" in llm.prompts[0]) == bool(expect)


async def test_api_settings_admin_and_generate_404():
    async with app_client(["gov_tags", "gov_inventory", "gov_ai_fill"], db=FakeDb(), user="bob", admins="alice") as c:
        assert (await c.get("/api/v1/gov_ai_fill/settings")).status_code == 403
        assert (await c.put("/api/v1/gov_ai_fill/settings", json={"sampling": True})).status_code == 403
        assert (await c.get("/api/v1/gov_ai_fill/status")).status_code == 200
        c.ctx.registry.register("service", "gov_tags", FakeTags())  # replaces the real one
        assert (await c.post("/api/v1/gov_ai_fill/generate", params={"fqn": T})).status_code == 404
    async with app_client(["gov_tags", "gov_inventory", "gov_ai_fill"], db=FakeDb(), user="alice", admins="alice") as c:
        assert (await c.get("/api/v1/gov_ai_fill/settings")).status_code == 200
        assert (await c.put("/api/v1/gov_ai_fill/settings", json={"sampling": True})).status_code == 200
