from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from console_api.features.dags import service as dags
from console_api.features.jobs import service as jobs
from console_api.features.jobs.registry_api import JobsService
from console_api.features.workflow_state_iceberg import definitions as D
from console_api.features.workflow_state_iceberg import service, store, sync
from console_api.testing import FakeDb, FakeTrino, app_client, make_ctx


class MemIceberg:
    """In-memory stand-in for the two Iceberg tables with the same MERGE keys as the real SQL."""

    def __init__(self) -> None:
        self.defs: list[dict[str, Any]] = []
        self.runs: dict[str, dict[str, Any]] = {}
        self.merges = 0

    def install(self, mp: pytest.MonkeyPatch) -> None:
        async def ensure(ctx: Any) -> None:
            return None

        async def merge_defs(ctx: Any, rows: list[dict[str, Any]]) -> None:
            self.merges += 1
            for r in rows:
                key = (r["cluster_id"], r["workflow_type"], r["workflow_id"], r["content_hash"])
                for e in self.defs:
                    same = (e["cluster_id"], e["workflow_type"], e["workflow_id"], e["content_hash"]) == key
                    if same and (e["version"] == r["version"] or r["workflow_type"] == "managed_mv"):
                        break
                else:
                    self.defs.append(dict(r))

        async def merge_runs(ctx: Any, rows: list[dict[str, Any]]) -> None:
            for r in rows:
                self.runs[r["run_id"]] = dict(r)

        async def read(ctx: Any, cluster_id: str, workflow_id: str | None = None, workflow_type: str | None = None,
                       as_of: datetime | None = None) -> list[dict[str, Any]]:
            out = []
            for r in sorted(self.defs, key=lambda x: (x["workflow_type"], x["workflow_id"], x["version"])):
                if r["cluster_id"] != cluster_id:
                    continue
                if workflow_id and r["workflow_id"] != workflow_id:
                    continue
                if workflow_type and r["workflow_type"] != workflow_type:
                    continue
                out.append({**r, "definition": json.loads(r["definition_json"])})
            return out

        mp.setattr(store, "ensure_tables", ensure)
        mp.setattr(store, "merge_definitions", merge_defs)
        mp.setattr(store, "merge_runs", merge_runs)
        mp.setattr(store, "read_definitions", read)


@pytest.fixture
def mem(monkeypatch: pytest.MonkeyPatch) -> MemIceberg:
    m = MemIceberg()
    m.install(monkeypatch)
    monkeypatch.setattr(sync, "_ready", False)
    return m


def spec(name: str = "etl", sql: str = "SELECT 1") -> dict[str, Any]:
    return {"name": name, "owner": "alice", "team": "data", "statements": [{"kind": "sql", "sql": sql}]}


# ---------------------------------------------------------------- pure / SQL shape


def test_hash_is_stable_and_order_independent() -> None:
    a = {"name": "x", "labels": {"b": 1, "a": 2}}
    b = {"labels": {"a": 2, "b": 1}, "name": "x"}
    assert D.content_hash(a) == D.content_hash(b)
    assert D.content_hash(a) != D.content_hash({**a, "name": "y"})


def test_merge_sql_keys_and_types() -> None:
    row = {"workflow_id": "etl", "workflow_type": "job", "version": 2, "name": "etl",
           "definition_json": "{\"a\":\"it's\"}", "author": None,
           "created_at": datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC), "content_hash": "h", "cluster_id": "dev"}
    sql = store.merge_definitions_sql([row])
    assert sql.startswith('MERGE INTO "iceberg"."console_meta"."workflow_definitions"')
    assert "t.content_hash = s.content_hash" in sql
    assert "WHEN NOT MATCHED THEN INSERT" in sql and "WHEN MATCHED" not in sql
    assert "CAST(2 AS integer)" in sql and "CAST(NULL AS varchar)" in sql
    assert "it''s" in sql
    assert "from_iso8601_timestamp('2026-01-02T03:04:05+00:00')" in sql


def test_runs_merge_and_ddl_shape() -> None:
    sql = store.merge_runs_sql([{"run_id": "r", "workflow_id": "w", "workflow_type": "job", "version": 1,
                                 "state": "succeeded", "trigger": "cron", "started_at": datetime.now(UTC),
                                 "finished_at": None, "node_states_json": "{}", "cluster_id": "dev"}])
    assert "ON t.run_id = s.run_id" in sql and "WHEN MATCHED THEN UPDATE" in sql
    ddl = " ".join(store.ddl())
    assert "partitioning = ARRAY['day(started_at)']" in ddl
    assert "CREATE SCHEMA IF NOT EXISTS" in ddl


def test_as_of_clause() -> None:
    sql = store.select_definitions_sql("dev", "etl", None, datetime(2026, 3, 1, 12, 0, tzinfo=UTC))
    assert "FOR TIMESTAMP AS OF TIMESTAMP '2026-03-01 12:00:00.000000 UTC'" in sql
    assert "workflow_id = 'etl'" in sql and "cluster_id = 'dev'" in sql
    assert "AS OF" not in store.select_definitions_sql("dev", "etl")


async def test_maintain_runs_optimize_on_both_tables() -> None:
    t = FakeTrino()
    ctx = make_ctx(db=FakeDb(), trino=t)
    res = await service.maintain(ctx)
    assert res["total"] == 2
    assert [c["sql"] for c in t.calls] == [
        'ALTER TABLE "iceberg"."console_meta"."workflow_definitions" EXECUTE optimize',
        'ALTER TABLE "iceberg"."console_meta"."workflow_runs" EXECUTE optimize']


async def test_history_endpoint_passes_as_of_and_guards_admin_routes() -> None:
    t = FakeTrino().when("workflow_definitions", columns=[
        "workflow_id", "workflow_type", "version", "name", "definition_json", "author", "created_at",
        "content_hash"], rows=[["etl", "job", 1, "etl", "{\"name\":\"etl\"}", "alice", "2026-01-01T00:00:00Z", "h"]])
    async with app_client(["jobs", "workflow_state_iceberg"], db=FakeDb(), trino=t, user="bob", admins="admin") as c:
        r = await c.get("/api/v1/workflow_state_iceberg/history/etl?as_of=2026-03-01T12:00:00Z")
        assert r.status_code == 200, r.text
        assert r.json()["total"] == 1 and r.json()["items"][0]["definition"] == {"name": "etl"}
        assert "FOR TIMESTAMP AS OF TIMESTAMP '2026-03-01 12:00:00.000000 UTC'" in t.calls[-1]["sql"]
        assert (await c.get("/api/v1/workflow_state_iceberg/history/etl?as_of=garbage")).status_code == 422
        for path, body in (("import", None), ("maintain", None), ("restore", {"workflow_id": "etl", "version": 1})):
            r = await c.post(f"/api/v1/workflow_state_iceberg/{path}", json=body)
            assert r.status_code == 403, path


# ---------------------------------------------------------------- against Postgres

FEATURES = ("jobs", "dags", "managed_mv", "workflow_state_iceberg")
pgm = pytest.mark.pg_features(*FEATURES)


def make_pg_ctx(db: Any) -> Any:
    ctx = make_ctx(db=db, trino=FakeTrino(), admins="admin")
    ctx.registry.register("service", "jobs", JobsService(ctx))
    return ctx


@pgm
async def test_job_edit_is_mirrored_and_restart_adds_no_duplicates(pg_db: Any, mem: MemIceberg) -> None:
    ctx = make_pg_ctx(pg_db)
    await jobs.create_job(ctx, spec(), "alice")
    r1 = await sync.sync_once(ctx)
    assert r1["definitions"] == 1 and len(mem.defs) == 1
    await jobs.update_job(ctx, "etl", {"statements": [{"kind": "sql", "sql": "SELECT 2"}]}, created_by="bob")
    await sync.sync_once(ctx)
    assert sorted(d["version"] for d in mem.defs) == [1, 2]
    assert json.loads(mem.defs[1]["definition_json"])["statements"][0]["sql"] == "SELECT 2"
    # idempotent: nothing new
    n = len(mem.defs)
    assert (await sync.sync_once(ctx))["definitions"] == 0
    # restart: new ctx + fresh process state, same db -> still no duplicates, no extra MERGE writes
    merges = mem.merges
    sync._ready = False
    ctx2 = make_pg_ctx(pg_db)
    assert (await sync.sync_once(ctx2))["definitions"] == 0
    assert len(mem.defs) == n and mem.merges == merges
    # even if the seen/watermark state were lost, the MERGE key prevents duplicates
    await pg_db.execute("DELETE FROM workflow_state_iceberg_seen")
    await pg_db.execute("DELETE FROM workflow_state_iceberg_watermarks")
    await sync.sync_once(ctx2)
    assert len(mem.defs) == n


@pgm
async def test_non_versioned_field_edit_creates_new_hash_row(pg_db: Any, mem: MemIceberg) -> None:
    ctx = make_pg_ctx(pg_db)
    await jobs.create_job(ctx, spec(), "alice")
    await sync.sync_once(ctx)
    await jobs.update_job(ctx, "etl", {"team": "other"})
    await sync.sync_once(ctx)
    assert len(mem.defs) == 2 and len({d["content_hash"] for d in mem.defs}) == 2


@pgm
async def test_import_into_wiped_db_restores_identical_hashes(pg_db: Any, mem: MemIceberg) -> None:
    ctx = make_pg_ctx(pg_db)
    await jobs.create_job(ctx, spec("a", "SELECT 1"), "alice")
    await jobs.create_job(ctx, spec("b", "SELECT 3"), "alice")
    await jobs.update_job(ctx, "a", {"statements": [{"kind": "sql", "sql": "SELECT 2"}], "description": "d"})
    jid = (await jobs.get_job(pg_db, "a"))["id"]
    bid = (await jobs.get_job(pg_db, "b"))["id"]
    await dags.create_dag(ctx, {"name": "flow",
                                "nodes": [{"key": "n1", "job_name": "a"}, {"key": "n2", "job_name": "b"}],
                                "edges": [{"from": "n1", "to": "n2"}], "max_parallel": 2, "team": "data"}, "alice")
    await sync.sync_once(ctx)
    before = {(d["workflow_type"], d["workflow_id"], d["version"]): d["content_hash"] for d in mem.defs}
    assert len(before) == 4  # a v1, a v2, b v1, flow v1
    # wipe
    await pg_db.execute("DELETE FROM dags_dags")
    await pg_db.execute("DELETE FROM jobs_jobs")
    await pg_db.execute("DELETE FROM workflow_state_iceberg_seen")
    await pg_db.execute("DELETE FROM workflow_state_iceberg_watermarks")
    res = await service.import_definitions(ctx)
    assert res["errors"] == [] and res["conflicts"] == []
    assert {c["workflow_id"] for c in res["created"]} == {"a", "b", "flow"}
    assert (await jobs.get_job(pg_db, "a"))["id"] != jid and (await jobs.get_job(pg_db, "b"))["id"] != bid
    n = len(mem.defs)
    sync._ready = False
    await sync.sync_once(ctx)
    after = {(d["workflow_type"], d["workflow_id"], d["version"]): d["content_hash"] for d in mem.defs}
    assert after == before and len(mem.defs) == n  # identical hashes, nothing new mirrored
    # second import: everything identical -> skipped
    res2 = await service.import_definitions(ctx)
    assert len(res2["skipped"]) == 3 and not res2["created"] and not res2["updated"]


@pgm
async def test_import_reports_conflict_and_fast_forwards(pg_db: Any, mem: MemIceberg) -> None:
    ctx = make_pg_ctx(pg_db)
    await jobs.create_job(ctx, spec("a", "SELECT 1"), "alice")
    await sync.sync_once(ctx)
    await jobs.update_job(ctx, "a", {"statements": [{"kind": "sql", "sql": "SELECT 2"}]})
    await sync.sync_once(ctx)
    # local rolled back to the state of v1 content (simulate a behind cluster)
    await pg_db.execute("DELETE FROM jobs_versions WHERE version = 2")
    await pg_db.execute("UPDATE jobs_jobs SET current_version = 1")
    res = await service.import_definitions(ctx)
    assert [u["workflow_id"] for u in res["updated"]] == ["a"]
    assert (await jobs.get_job(pg_db, "a"))["current_version"] == 2
    # diverge locally -> conflict, nothing overwritten
    await jobs.update_job(ctx, "a", {"statements": [{"kind": "sql", "sql": "SELECT 99"}]})
    res = await service.import_definitions(ctx)
    assert [c["workflow_id"] for c in res["conflicts"]] == ["a"]
    cur = await jobs.get_version(pg_db, (await jobs.get_job(pg_db, "a"))["id"], 3)
    assert cur["statements"][0]["sql"] == "SELECT 99"


@pgm
async def test_restore_creates_a_new_local_version(pg_db: Any, mem: MemIceberg) -> None:
    ctx = make_pg_ctx(pg_db)
    await jobs.create_job(ctx, spec("a", "SELECT 1"), "alice")
    await jobs.update_job(ctx, "a", {"statements": [{"kind": "sql", "sql": "SELECT 2"}]})
    await sync.sync_once(ctx)
    out = await service.restore(ctx, "a", 1, user="admin")
    assert out["new_version"] == 3 and out["restored_version"] == 1
    job = await jobs.get_job(pg_db, "a")
    assert job["current_version"] == 3
    v3 = await jobs.get_version(pg_db, job["id"], 3)
    assert v3["statements"][0]["sql"] == "SELECT 1" and v3["created_by"] == "admin"
    assert any(d["version"] == 3 for d in mem.defs)  # mirrored right away
    with pytest.raises(service.NotFound):
        await service.restore(ctx, "a", 9)


@pgm
async def test_runs_mirrored_once_and_merge_by_run_id(pg_db: Any, mem: MemIceberg) -> None:
    ctx = make_pg_ctx(pg_db)
    jid = await jobs.create_job(ctx, spec("a"), "alice")
    for state in ("succeeded", "failed"):
        await pg_db.execute(
            "INSERT INTO jobs_runs (id, job_id, version, state, started_at, finished_at) "
            "VALUES (gen_random_uuid(), %s, 1, %s, now() - interval '1 minute', now())", jid, state)
    await pg_db.execute(
        "INSERT INTO jobs_runs (id, job_id, version, state, started_at) "
        "VALUES (gen_random_uuid(), %s, 1, 'running', now())", jid)
    r = await sync.sync_once(ctx)
    assert r["runs"] == 2 and len(mem.runs) == 2  # the running one waits for its end
    assert {x["state"] for x in mem.runs.values()} == {"succeeded", "failed"}
    assert (await sync.sync_once(ctx))["runs"] == 0


async def test_history_accepts_dag_uuid_and_maps_to_name() -> None:
    class Db(FakeDb):
        async def fetchrow(self, sql: str, *args: Any) -> Any:
            return {"name": "etl_dag"} if "dags_dags" in sql else None

    t = FakeTrino().when("workflow_definitions", columns=[
        "workflow_id", "workflow_type", "version", "name", "definition_json", "author", "created_at",
        "content_hash"], rows=[["etl_dag", "dag", 1, "etl_dag", "{}", "a", "2026-01-01T00:00:00Z", "h"]])
    wid = "d9e78cea-3769-4c07-9150-88199bfacac4"
    feats = ["jobs", "dags", "workflow_state_iceberg"]
    async with app_client(feats, db=Db(), trino=t, user="bob", admins="admin") as c:
        r = await c.get(f"/api/v1/workflow_state_iceberg/history/{wid}")
        assert r.status_code == 200, r.text
        assert r.json()["workflow_id"] == "etl_dag" and r.json()["total"] == 1
        assert "etl_dag" in t.calls[-1]["sql"] and wid not in t.calls[-1]["sql"]
