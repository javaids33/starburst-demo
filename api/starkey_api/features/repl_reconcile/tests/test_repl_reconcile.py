from __future__ import annotations

from typing import Any

import pytest

from starkey_api.features.repl_reconcile import engine, worker
from starkey_api.testing.db import app_client, make_ctx
from starkey_api.testing.trino import FakeTrino

pytestmark = pytest.mark.pg_features("repl_jobs", "repl_reconcile")

JOB = {"id": 7, "name": "orders", "source_catalog": "src_pg", "src_schema": "public", "src_table": "orders",
       "target_catalog": "iceberg", "target_schema": "s", "target_table": "orders", "mode": "incremental",
       "pk_columns": ["a", "b"], "cursor_column": "updated_at"}


class FakeJobs:
    def __init__(self, job: dict[str, Any] | None = JOB) -> None:
        self.job = job

    async def get(self, job_id: Any) -> dict[str, Any] | None:
        return self.job if self.job and int(job_id) == self.job["id"] else None


def _ctx(pg_db: Any, trino: FakeTrino, job: dict[str, Any] | None = JOB) -> Any:
    ctx = make_ctx(db=pg_db, trino=trino, admins="admin")
    ctx.registry.register("service", "repl_jobs", FakeJobs(job))
    return ctx


def test_sql_exact() -> None:
    assert engine.row_key_expr(["a", "b"]) == (
        "concat_ws('|', coalesce(CAST(\"a\" AS varchar), '\\N'), coalesce(CAST(\"b\" AS varchar), '\\N'))")
    sql = engine.bucket_sql('"c"."s"."t"', ["a"])
    assert "bitwise_and(h, 255)" in sql and "bitwise_xor_agg(h)" in sql and "count(*)" in sql
    assert "from_big_endian_64(xxhash64(to_utf8(" in sql and "abs(" not in sql
    assert engine.delete_sql('"c"."s"."t"', ["a"], ["1", "it's"]).endswith("IN ('1', 'it''s')")
    assert engine.diff_buckets({1: (2, 5), 2: (1, 1)}, {1: (2, 5), 2: (1, 9), 3: (1, 1)}) == [2, 3]
    with pytest.raises(ValueError):
        engine.row_key_expr(["a"]) and engine.pk_columns({"pk_columns": ["a; DROP"]})


async def test_counts_mode_no_pk(pg_db: Any) -> None:
    t = FakeTrino()
    t.when(r'FROM "src_pg"', ["c", "m"], [[10, "2026-01-02"]])
    t.when(r'FROM "iceberg"', ["c", "m"], [[8, "2026-01-01"]])
    job = {**JOB, "pk_columns": []}
    row = await engine.reconcile(_ctx(pg_db, t, job), job, "counts")
    assert (row["source_count"], row["target_count"], row["missing_in_target"], row["extra_in_target"]) == (10, 8, 2, 0)
    assert row["max_cursor_source"] == "2026-01-02" and row["error"] is None
    assert all(c["source"] == "starkey-repl_reconcile" for c in t.calls)


async def test_keys_detects_and_applies_deletes(pg_db: Any) -> None:
    t = FakeTrino()
    t.when(r"^EXPLAIN", ["Query Plan"], [["TableScan[src_pg]"]])
    t.when(r'FROM "src_pg".*GROUP BY', ["b", "c", "x"], [[1, 2, 11], [2, 1, 22]])
    t.when(r'FROM "iceberg".*GROUP BY', ["b", "c", "x"], [[1, 2, 11], [2, 3, 99]])
    t.when(r'FROM "src_pg".*IN \(2\)', ["k"], [["1|x"]])
    t.when(r'FROM "iceberg".*IN \(2\)', ["k"], [["1|x"], ["2|\\N"], ["3|y"]])
    ctx = _ctx(pg_db, t)
    row = await engine.reconcile(ctx, JOB, "keys")
    assert row["extra_in_target"] == 2 and row["missing_in_target"] == 0 and row["applied"] is False
    assert row["extra_keys_sample"] == ["2|\\N", "3|y"] and row["source_pushdown"] is True
    assert not [c for c in t.calls if c["sql"].startswith("DELETE")]
    row = await engine.reconcile(ctx, JOB, "keys", apply_deletes=True)
    deletes = [c["sql"] for c in t.calls if c["sql"].startswith("DELETE")]
    assert len(deletes) == 1 and "IN ('2|\\N', '3|y')" in deletes[0] and row["applied"] is True


async def test_delete_batches_of_1000(pg_db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    t = FakeTrino()
    t.when(r'FROM "src_pg".*GROUP BY', ["b", "c", "x"], [[1, 0, 0]])
    t.when(r'FROM "iceberg".*GROUP BY', ["b", "c", "x"], [[1, 2500, 5]])
    t.when(r'FROM "src_pg".*IN \(1\)', ["k"], [])
    t.when(r'FROM "iceberg".*IN \(1\)', ["k"], [[f"{i}|x"] for i in range(2500)])
    await engine.reconcile(_ctx(pg_db, t), JOB, "keys", apply_deletes=True)
    assert len([c for c in t.calls if c["sql"].startswith("DELETE")]) == 3


async def test_error_recorded_and_rules(pg_db: Any) -> None:
    t = FakeTrino().when(r"count\(\*\)", error="boom")
    row = await engine.reconcile(_ctx(pg_db, t), JOB, "counts")
    assert row["error"] == "boom" and row["source_count"] is None
    with pytest.raises(engine.ReconcileError):
        await engine.reconcile(_ctx(pg_db, t), JOB, "counts", apply_deletes=True)


async def test_api_admin_guard_and_runs(pg_db: Any) -> None:
    t = FakeTrino().when(r"count\(\*\)", ["c", "m"], [[1, "x"]])
    ctx = _ctx(pg_db, t)
    async with app_client(["repl_jobs", "repl_reconcile"], ctx=ctx, user="bob") as c:
        ctx.registry.register("service", "repl_jobs", FakeJobs())
        r = await c.post("/api/v1/repl_reconcile/run", json={"job_id": 7, "mode": "keys", "apply_deletes": True})
        assert r.status_code == 403
        r = await c.post("/api/v1/repl_reconcile/run", json={"job_id": 7, "mode": "counts"})
        assert r.status_code == 201 and r.json()["source_count"] == 1
        assert (await c.post("/api/v1/repl_reconcile/run", json={"job_id": 99})).status_code == 404
        r = await c.get("/api/v1/repl_reconcile/runs", params={"job_id": 7})
        assert r.json()["total"] == 1
        assert (await c.put("/api/v1/repl_reconcile/settings/7", json={"nightly": True})).status_code == 403


async def test_nightly_worker(pg_db: Any) -> None:
    t = FakeTrino().when(r'GROUP BY', ["b", "c", "x"], [])
    ctx = _ctx(pg_db, t)
    await pg_db.execute("INSERT INTO repl_reconcile_settings (job_id, nightly) VALUES (7, true)")
    assert await worker.tick(ctx) == 1
    assert await worker.tick(ctx) == 0  # already ran within the interval
    assert not [c for c in t.calls if c["sql"].startswith("DELETE")]
