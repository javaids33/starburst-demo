from __future__ import annotations

from typing import Any

import pytest

from console_api.core import comments
from console_api.features.managed_mv import service
from console_api.features.managed_mv.bundle import ManagedMvBundleProvider
from console_api.testing.db import assert_run_finished_once
from console_api.testing.trino import FakeTrino

SPEC = {
    "catalog": "iceberg", "schema_name": "marts", "name": "m1", "owner": "alice", "team": "data",
    "description": "nations",
    "definition_sql": "SELECT nationkey, count(*) AS n FROM iceberg.tpch_raw.nation GROUP BY 1",
}

pytestmark = pytest.mark.pg_features("jobs", "schedules", "freshness", "lineage", "incidents", "managed_mv")


def sqls(trino: FakeTrino) -> list[str]:
    return [c["sql"] for c in trino.calls]


async def test_create_builds_job_and_depends_on(ctx: Any) -> None:
    d = await service.create_mv(ctx, SPEC, "alice")
    assert d["fqn"] == "iceberg.marts.m1"
    assert d["depends_on"] == ["iceberg.tpch_raw.nation"]
    assert d["live_version"] == 0 and d["keep_versions"] == 2
    job = await ctx.registry.service("jobs").get_job(d["job_id"])
    assert job["generated"] and job["generated_by"] == "managed_mv"
    with pytest.raises(service.Conflict):
        await service.create_mv(ctx, SPEC, "alice")


@pytest.mark.parametrize("bad", [
    {"definition_sql": "DELETE FROM x"},
    {"definition_sql": "SELECT 1; SELECT 2"},
    {"name": "bad name"},
    {"refresh_mode": "append_incremental"},
    {"refresh_mode": "bogus"},
])
async def test_validation(ctx: Any, bad: dict[str, Any]) -> None:
    with pytest.raises(service.MvError):
        await service.create_mv(ctx, {**SPEC, **bad})


async def test_refresh_replace_swaps_view_and_stamps(ctx: Any, trino: FakeTrino, rec: Any) -> None:
    d = await service.create_mv(ctx, SPEC, "alice")
    out = await service.refresh_now(ctx, d["id"])
    assert out["version"] == 1 and out["rows"] == 25
    s = sqls(trino)
    ctas = next(i for i, q in enumerate(s) if q.startswith('CREATE TABLE "iceberg"."marts"."m1__v1" AS'))
    swap = next(i for i, q in enumerate(s) if q.startswith('CREATE OR REPLACE VIEW "iceberg"."marts"."m1" AS SELECT *'))
    cmt = next(i for i, q in enumerate(s) if q.startswith('COMMENT ON VIEW "iceberg"."marts"."m1"'))
    assert ctas < swap < cmt
    stmt = next(q for q in s if q.startswith("COMMENT ON VIEW"))
    tail = comments.split_tail(stmt.split(" IS ", 1)[1].strip("'"))[1]
    assert tail["mv"] is True and "last_refreshed" in tail
    row = await ctx.db.fetchrow("SELECT * FROM managed_mv_defs WHERE id = %s", d["id"])
    assert row["live_version"] == 1
    ref = await ctx.db.fetchrow("SELECT * FROM managed_mv_refreshes WHERE mv_id = %s", d["id"])
    assert ref["state"] == "succeeded" and ref["physical_table"] == "m1__v1"
    assert ref["source_snapshots"] == {"iceberg.tpch_raw.nation": 111}
    assert ("iceberg.marts.m1", "mv") in rec.kinds
    assert rec.stamped == ["iceberg.marts.m1"]  # the view's freshness is its refresh time
    assert rec.resolved == ["mv:iceberg.marts.m1"]
    node = await ctx.db.fetchrow("SELECT kind FROM lineage_nodes WHERE id = 'iceberg.marts.m1'")
    assert node["kind"] == "mv"
    pub = await ctx.db.fetch(f"SELECT * FROM {ctx.db.public_schema}.managed_mv_refreshes_v")
    assert pub[0]["target_fqn"] == "iceberg.marts.m1" and pub[0]["state"] == "succeeded"


async def test_comment_preserves_existing_tail(ctx: Any, trino: FakeTrino) -> None:
    d = await service.create_mv(ctx, SPEC, "alice")
    trino.when(r"table_comments", rows=[['old [console:{"tag":"x"}]']])
    await service.refresh_now(ctx, d["id"])
    stmt = next(q for q in sqls(trino) if q.startswith("COMMENT ON VIEW"))
    assert 'old [console:{"last_refreshed"' in stmt and '"tag":"x"' in stmt


async def test_versions_pruned_beyond_keep(ctx: Any, trino: FakeTrino) -> None:
    d = await service.create_mv(ctx, SPEC, "alice")
    for n in (1, 2, 3):
        trino.when(r"^SHOW TABLES", rows=[[f"m1__v{i}"] for i in range(1, n + 1)] + [["m1__other"], ["m1x__v1"]])
        await service.refresh_now(ctx, d["id"])
    drops = [q for q in sqls(trino) if q.startswith("DROP TABLE") and "__v" in q]
    assert 'DROP TABLE IF EXISTS "iceberg"."marts"."m1__v1"' in drops  # dropped once v3 is live (keep 2)
    assert not any(q.endswith('"m1__v2"') or q.endswith('"m1__v3"') for q in drops[-1:])
    assert not any("m1x__v1" in q or "m1__other" in q for q in drops)


async def test_failed_refresh_keeps_old_version(ctx: Any, trino: FakeTrino, rec: Any) -> None:
    d = await service.create_mv(ctx, SPEC, "alice")
    await service.refresh_now(ctx, d["id"])
    trino.calls.clear()
    trino.when(r"^CREATE TABLE .* AS", error="boom: table scan failed")
    with pytest.raises(service.MvRefreshError):
        await service.refresh_now(ctx, d["id"])
    assert not any(q.startswith("CREATE OR REPLACE VIEW") for q in sqls(trino))
    live = await ctx.db.fetchval("SELECT live_version FROM managed_mv_defs WHERE id = %s", d["id"])
    assert live == 1
    last = await ctx.db.fetchrow("SELECT * FROM managed_mv_refreshes WHERE mv_id = %s ORDER BY id DESC", d["id"])
    assert last["state"] == "failed" and "boom" in last["error"]
    assert rec.opened[0]["kind"] == "refresh_failed" and rec.opened[0]["dedup_key"] == "mv:iceberg.marts.m1"
    assert 'DROP TABLE IF EXISTS "iceberg"."marts"."m1__v2"' in sqls(trino)


async def test_append_incremental(ctx: Any, trino: FakeTrino) -> None:
    d = await service.create_mv(
        ctx, {**SPEC, "refresh_mode": "append_incremental", "incremental_key": "nationkey"}, "alice")
    await service.refresh_now(ctx, d["id"])  # first refresh builds v1 by CTAS
    trino.calls.clear()
    out = await service.refresh_now(ctx, d["id"])
    assert out["version"] == 1
    s = sqls(trino)
    ins = next(q for q in s if q.startswith("INSERT INTO"))
    assert ins.startswith('INSERT INTO "iceberg"."marts"."m1__v1" SELECT * FROM (SELECT nationkey')
    assert '"nationkey" > (SELECT max("nationkey") FROM "iceberg"."marts"."m1__v1")' in ins
    assert not any(q.startswith("CREATE TABLE") for q in s)


async def test_staleness(ctx: Any, trino: FakeTrino) -> None:
    d = await service.create_mv(ctx, SPEC, "alice")
    assert (await service.staleness(ctx, d["id"]))["stale"] is True  # never refreshed
    await service.refresh_now(ctx, d["id"])
    st = await service.staleness(ctx, d["id"])
    assert st["stale"] is False
    assert st["sources"] == [{"fqn": "iceberg.tpch_raw.nation", "stored": "111", "head": "111"}]
    trino.when(r"\$snapshots", rows=[[222]])
    st = await service.staleness(ctx, d["id"])
    assert st["stale"] is True and st["sources"][0]["head"] == "222"


async def test_io_inputs_snapshots_preferred(ctx: Any, trino: FakeTrino, monkeypatch: pytest.MonkeyPatch) -> None:
    d = await service.create_mv(ctx, SPEC, "alice")
    trino.when(r"^CREATE TABLE .* AS", rows=[[3]], query_id="q_ctas")
    io = [{"fqn": "iceberg.tpch_raw.nation", "meta_kind": None, "snapshotId": 777}]

    async def fetchrow(sql: str, *a: Any) -> Any:
        return {"io_inputs": io}

    real = ctx.db.fetchrow

    async def routed(sql: str, *a: Any) -> Any:
        return await fetchrow(sql, *a) if "FROM query_events" in sql else await real(sql, *a)

    monkeypatch.setattr(ctx.db, "fetchrow", routed, raising=False)
    out = await service.refresh_now(ctx, d["id"])
    assert out["source_snapshots"] == {"iceberg.tpch_raw.nation": 777}


async def test_job_run_publishes_run_finished_once(ctx: Any, drain: Any) -> None:
    d = await service.create_mv(ctx, SPEC, "alice")
    rid = await service.ManagedMvService(ctx).refresh(d["id"])
    await drain(ctx)
    run = await ctx.registry.service("jobs").get_run(rid)
    assert run["state"] == "succeeded" and run["outputs"] == ["iceberg.marts.m1"]
    fin = assert_run_finished_once(ctx.bus, rid)
    assert fin["outputs"] == ["iceberg.marts.m1"] and fin["state"] == "succeeded"
    ref = await ctx.db.fetchrow("SELECT job_run_id FROM managed_mv_refreshes WHERE mv_id = %s", d["id"])
    assert str(ref["job_run_id"]) == rid


async def test_schedule_target_enqueues(ctx: Any) -> None:
    d = await service.create_mv(ctx, SPEC, "alice")
    fn = ctx.registry.get("schedule_target", "mv")
    rid = await fn(ctx, d["id"], {}, "cron")
    assert (await ctx.registry.service("jobs").get_run(rid))["state"] == "queued"


async def test_managed_fqns_and_get(ctx: Any) -> None:
    d = await service.create_mv(ctx, SPEC, "alice")
    await service.refresh_now(ctx, d["id"])
    svc = ctx.registry.service("managed_mv")
    names = await svc.managed_fqns()
    assert "iceberg.marts.m1" in names and "iceberg.marts.m1__v1" in names
    assert (await svc.get("iceberg.marts.m1"))["id"] == d["id"]
    assert await svc.get("iceberg.marts.nope") is None


async def test_adopt_entries(ctx: Any, rec: Any) -> None:
    entries = [
        {"kind": "view", "fqn": "iceberg.stg.v", "sql": "SELECT 1"},
        {"kind": "mv", "name": "mart_x", "fqn": "iceberg.marts.mart_x",
         "sql": "SELECT nationkey FROM iceberg.tpch_raw.nation",
         "depends_on": ["iceberg.tpch_raw.nation"], "refresh_cron": "0 2 * * *", "description": "d"},
    ]
    r = await service.adopt_entries(ctx, entries, "admin")
    assert r["adopted"] == ["iceberg.marts.mart_x"]
    d = await service.get_def(ctx.db, "iceberg.marts.mart_x")
    assert d["live_version"] == 1
    assert (await service.staleness(ctx, d["id"]))["stale"] is False
    again = await service.adopt_entries(ctx, entries, "admin")
    assert again["adopted"] == [] and again["skipped"][0]["reason"] == "already managed"


async def test_bundle_roundtrip(ctx: Any) -> None:
    d = await service.create_mv(ctx, {**SPEC, "description": 'x [console:{"mv":true}]'}, "alice")
    p = ManagedMvBundleProvider()
    files = {f.path: f.content for f in await p.export(ctx, None)}
    assert list(files) == ["managed_mv/iceberg.marts.m1.yaml"]
    assert b"console:" not in files["managed_mv/iceberg.marts.m1.yaml"]
    assert (await p.plan(ctx, files))[0].action == "noop"
    await service.delete_mv(ctx, d["id"], drop_objects=False)
    item = (await p.plan(ctx, files))[0]
    assert item.action == "create"
    assert (await p.apply(ctx, item)).status == "ok"
    assert await service.get_def(ctx.db, "iceberg.marts.m1") is not None


async def test_delete_drops_objects(ctx: Any, trino: FakeTrino) -> None:
    d = await service.create_mv(ctx, SPEC, "alice")
    await service.refresh_now(ctx, d["id"])
    trino.calls.clear()
    assert await service.delete_mv(ctx, d["id"])
    s = sqls(trino)
    assert 'DROP VIEW IF EXISTS "iceberg"."marts"."m1"' in s
    assert 'DROP TABLE IF EXISTS "iceberg"."marts"."m1__v1"' in s
    assert await ctx.db.fetchval("SELECT count(*) FROM jobs_jobs WHERE generated_by = 'managed_mv'") == 0


async def test_depends_on_maps_physical_versions_to_mv_views(ctx: Any, trino: FakeTrino) -> None:
    """EXPLAIN IO reports another MV's live m1__v1 table; depends_on must name the MV view m1."""
    await service.create_mv(ctx, SPEC, "alice")
    trino.when(r"^EXPLAIN", rows=[['{"inputTableColumnInfos":['
                                   '{"table":{"catalog":"iceberg","schemaTable":{"schema":"marts","table":"m1__v1"}}},'
                                   '{"table":{"catalog":"iceberg","schemaTable":{"schema":"raw","table":"x__v2"}}}]}']])
    d = await service.create_mv(ctx, {**SPEC, "name": "m2", "definition_sql": "SELECT * FROM iceberg.marts.m1"},
                                "alice")
    assert d["depends_on"] == ["iceberg.marts.m1", "iceberg.raw.x__v2"]


def test_logical_source_strips_version() -> None:
    assert service.logical_source("iceberg.a.T__v12") == "iceberg.a.t"
    assert service.logical_source("iceberg.a.t") == "iceberg.a.t"


async def test_staleness_one_row_per_source_and_string_ids(ctx: Any, trino: FakeTrino) -> None:
    d = await service.create_mv(ctx, SPEC, "alice")
    big = 6947974771999644123
    trino.when(r"\$snapshots", rows=[[big]])
    await service.refresh_now(ctx, d["id"])
    await ctx.db.execute(
        "UPDATE managed_mv_refreshes SET source_snapshots = %s WHERE mv_id = %s",
        service.Jsonb({"iceberg.tpch_raw.nation__v3": big}), d["id"],
    )
    st = await service.staleness(ctx, d["id"])
    assert [s["fqn"] for s in st["sources"]] == ["iceberg.tpch_raw.nation"]
    assert st["sources"][0]["stored"] == str(big) and st["sources"][0]["head"] == str(big)
    assert st["last_failure"] is None


async def test_staleness_reports_failed_refresh(ctx: Any, trino: FakeTrino) -> None:
    d = await service.create_mv(ctx, SPEC, "alice")
    await service.refresh_now(ctx, d["id"])
    await ctx.db.execute(
        "INSERT INTO managed_mv_refreshes (mv_id, state, finished_at, error) "
        "VALUES (%s, 'failed', now(), 'boom')", d["id"],
    )
    st = await service.staleness(ctx, d["id"])
    assert st["stale"] is True and st["last_failure"]["error"] == "boom"


async def test_delete_removes_schedule_and_recreate_with_cron(ctx: Any, trino: FakeTrino) -> None:
    from console_api.features.schedules import registry_hooks

    if ctx.registry.service("schedules") is None:
        await registry_hooks.startup(ctx)
    spec = {**SPEC, "refresh_cron": "0 3 * * *"}
    d = await service.create_mv(ctx, spec, "alice")
    assert await ctx.db.fetchval("SELECT count(*) FROM schedules_schedules WHERE target_type = 'mv'") == 1
    assert await service.delete_mv(ctx, d["id"])
    assert await ctx.db.fetchval("SELECT count(*) FROM schedules_schedules WHERE target_type = 'mv'") == 0
    d2 = await service.create_mv(ctx, spec, "alice")
    assert d2["id"] != d["id"]
    assert await ctx.db.fetchval("SELECT count(*) FROM schedules_schedules WHERE target_type = 'mv'") == 1
