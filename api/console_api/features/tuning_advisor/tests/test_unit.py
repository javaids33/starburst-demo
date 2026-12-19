"""Unit tests: rule fixtures (firing / non-firing), framework discovery, allowlist, apply guard."""

from __future__ import annotations

from typing import Any

from console_api.features.tuning_advisor.router import allowlisted
from console_api.features.tuning_advisor.rules import Window, discover, r1_queueing, r2_spill, r3_limits, r4_planning
from console_api.features.tuning_advisor.worker import reopens, run_rules
from console_api.testing import FakeDb, app_client, make_ctx
from console_api.testing.trino import FakeTrino

W = Window(hours=24)
SAMPLES = [{"query_id": f"q{i}", "queued_s": 40.0 - i, "spilled_bytes": 5, "peak_user_memory_bytes": 2 * 1024**3,
            "wall_s": 600.0, "error_code": "EXCEEDED_TIME_LIMIT", "planning_s": 5.0} for i in range(5)]


def test_discover_finds_r1_to_r4():
    assert [m.RULE_ID for m in discover()][:4] == ["R1", "R2", "R3", "R4"]


async def test_r1_fires_on_high_p95_and_not_when_healthy():
    db = FakeDb().when("percentile_cont", [{"rg": "global.adhoc", "n": 100, "p95": 12.0, "frac_long": 0.01}])
    db.when("ORDER BY queued_s DESC", SAMPLES)
    out = await r1_queueing.evaluate(make_ctx(db=db), W)
    assert len(out) == 1 and out[0].scope_type == "resource_group" and out[0].scope_name == "global.adhoc"
    assert len({e["query_id"] for e in out[0].evidence}) >= 3
    ok = FakeDb().when("percentile_cont", [{"rg": "g", "n": 100, "p95": 1.0, "frac_long": 0.01}])
    assert await r1_queueing.evaluate(make_ctx(db=ok), W) == []


async def test_r1_fires_on_long_queue_fraction():
    db = FakeDb().when("percentile_cont", [{"rg": "g", "n": 50, "p95": 2.0, "frac_long": 0.10}]).when(
        "ORDER BY queued_s DESC", SAMPLES)
    out = await r1_queueing.evaluate(make_ctx(db=db), W)
    assert len(out) == 1


async def test_r2_spill_fires_and_nonfiring():
    db = FakeDb().when("spilled_bytes > 0 AND end_time", [{"user_name": "alice", "n": 4, "spilled": 10**9,
                                                           "peak": 3 * 1024**3}])
    db.when("ORDER BY spilled_bytes DESC", SAMPLES)
    out = await r2_spill.evaluate(make_ctx(db=db), W)
    assert out[0].suggested_change["name"] == "query_max_memory_per_node"
    assert out[0].suggested_change["to"] == "4GB" and len(out[0].evidence) >= 3
    assert await r2_spill.evaluate(make_ctx(db=FakeDb()), W) == []


async def test_r3_limits_fires_and_nonfiring():
    db = FakeDb().when("error_code = ANY", [{"user_name": "bob", "error_code": "EXCEEDED_TIME_LIMIT", "n": 3,
                                             "peak": None, "wall": 600.0}])
    db.when("ORDER BY end_time DESC", SAMPLES)
    out = await r3_limits.evaluate(make_ctx(db=db), W)
    assert out[0].suggested_change["name"] == "query_max_run_time" and out[0].suggested_change["to"] == "20m"
    assert out[0].scope_name == "bob/query_max_run_time"
    assert await r3_limits.evaluate(make_ctx(db=FakeDb()), W) == []


def _r4_ctx(manifests: int) -> Any:
    db = FakeDb().when("unnest\\(tables\\)", [{"table_fqn": "iceberg.s.t", "n": 9, "planning": 50.0, "wall": 100.0}])
    db.when("ORDER BY planning_s DESC", SAMPLES)
    trino = FakeTrino().when("manifests", rows=[[manifests]])
    return make_ctx(db=db, trino=trino)


async def test_r4_fires_with_many_manifests_and_not_with_few():
    out = await r4_planning.evaluate(_r4_ctx(500), W)
    assert out[0].suggested_change["sql"] == 'ALTER TABLE "iceberg"."s"."t" EXECUTE optimize'
    assert len(out[0].evidence) >= 3
    assert await r4_planning.evaluate(_r4_ctx(5), W) == []


async def test_r4_skips_non_iceberg_table():
    ctx = _r4_ctx(500)
    ctx.trino.when("manifests", error="Table not found")
    assert await r4_planning.evaluate(ctx, W) == []


def test_allowlist():
    t = '"iceberg"."s"."t"'
    assert allowlisted(f"ALTER TABLE {t} EXECUTE optimize")
    assert allowlisted(f"ALTER TABLE {t} EXECUTE expire_snapshots(retention_threshold => '7d')")
    assert allowlisted(f"ALTER TABLE {t} EXECUTE expire_snapshots(retention_threshold => '30d')")
    assert not allowlisted(f"ALTER TABLE {t} EXECUTE expire_snapshots(retention_threshold => '1d')")
    assert not allowlisted(f"ALTER TABLE {t} EXECUTE remove_orphan_files")
    assert not allowlisted(f"DROP TABLE {t}")
    assert not allowlisted(f"ALTER TABLE {t} EXECUTE optimize; DROP TABLE {t}")
    assert not allowlisted("SET SESSION query_max_memory_per_node = '4GB'")
    assert not allowlisted(None)


def test_reopens_only_when_worse():
    assert not reopens("open", None, "critical")
    assert not reopens("dismissed", "warning", "warning")
    assert not reopens("dismissed", "critical", "warning")
    assert reopens("dismissed", "warning", "critical")


async def test_run_rules_isolates_rule_failure():
    db = FakeDb().when("percentile_cont", error=RuntimeError("boom"))
    res = await run_rules(make_ctx(db=db))
    assert "R1" in res["errors"] and res["rules"][:4] == ["R1", "R2", "R3", "R4"]


async def test_apply_outside_allowlist_returns_400_with_sql():
    row = {"id": 1, "rule_id": "R2", "severity": "warning", "scope_type": "session", "scope_name": "alice",
           "title": "t", "recommendation": "r", "evidence": [], "status": "open", "first_seen": None,
           "last_seen": None, "suggested_change": {"kind": "session_property", "name": "query_max_memory_per_node",
                                                   "from": "default", "to": "4GB", "sql": None}}
    db = FakeDb().when("FROM tuning_advisor_findings WHERE id", [row])
    async with app_client(["tuning_advisor"], db=db, user="admin", trino=FakeTrino()) as c:
        r = await c.post("/api/v1/tuning_advisor/findings/1/apply")
        assert r.status_code == 400
        assert "SET SESSION query_max_memory_per_node = '4GB'" in r.json()["detail"]["sql"]
    async with app_client(["tuning_advisor"], db=db, user="nobody", trino=FakeTrino()) as c:
        assert (await c.post("/api/v1/tuning_advisor/findings/1/apply")).status_code == 403


async def test_apply_allowlisted_runs_sql_and_marks_applied():
    sql = 'ALTER TABLE "iceberg"."s"."t" EXECUTE optimize'
    row = {"id": 2, "rule_id": "R4", "severity": "warning", "scope_type": "table", "scope_name": "iceberg.s.t",
           "title": "t", "recommendation": "r", "evidence": [], "status": "open", "first_seen": None,
           "last_seen": None, "suggested_change": {"kind": "sql", "sql": sql}}
    db = FakeDb().when("FROM tuning_advisor_findings WHERE id", [row])
    trino = FakeTrino()
    async with app_client(["tuning_advisor"], db=db, user="admin", trino=trino) as c:
        r = await c.post("/api/v1/tuning_advisor/findings/2/apply")
        assert r.status_code == 200 and r.json()["status"] == "applied"
    assert trino.calls[-1]["sql"] == sql and trino.calls[-1]["source"] == "console-tuning_advisor"
    assert db.calls("SET status = 'applied'")
