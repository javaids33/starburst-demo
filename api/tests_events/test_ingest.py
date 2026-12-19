import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI

from starkey_api.core import events, watermark
from starkey_api.testing.events import load_fixture, make_trino_event

pytestmark = pytest.mark.asyncio


async def put(ctx, body, header=None):
    return await events.Ingestor().process(ctx, body, header)


async def one(ctx, qid):
    return await ctx.db.fetchrow("SELECT * FROM query_events WHERE query_id = %s", qid)


async def test_select_row_with_fingerprint_and_healthcheck_dropped(ctx):
    assert await put(ctx, load_fixture("completed_select"))
    q = load_fixture("completed_select")["metadata"]["queryId"]
    row = await one(ctx, q)
    assert row["state"] == "FINISHED" and len(row["fingerprint"]) == 16 and row["completed_seq"] >= 1
    hc = make_trino_event(query_id="hc1", source="starkey-healthcheck", sql="SELECT 1")
    assert not await put(ctx, hc)
    assert await one(ctx, "hc1") is None
    assert [t for t, _ in ctx.bus.published] == ["query.completed"]
    assert "io_inputs" not in ctx.bus.published[0][1]


async def test_failed_analysis_insert_and_insert_select(ctx):
    await put(ctx, load_fixture("completed_failed_analysis"))
    await put(ctx, load_fixture("completed_insert"))
    f = await one(ctx, load_fixture("completed_failed_analysis")["metadata"]["queryId"])
    assert f["error_type"] == "USER_ERROR" and f["output_table"] == "iceberg.scratch_api_events.t2"
    assert f["output_table_source"] == "parsed"
    i = await one(ctx, load_fixture("completed_insert")["metadata"]["queryId"])
    assert i["output_table_source"] == "io" and i["column_lineage"]["columns"][0]["sources"]
    assert i["io_inputs"][0]["snapshotId"] == 8363876249244161380
    plan = await ctx.db.fetchrow("SELECT * FROM query_event_plans WHERE query_id = %s", i["query_id"])
    assert plan["plan"] and plan["json_plan"] is not None and plan["operator_summaries"]


async def test_meta_read_row(ctx):
    await put(ctx, load_fixture("completed_meta_read"))
    r = await one(ctx, load_fixture("completed_meta_read")["metadata"]["queryId"])
    assert r["tables"] == ["iceberg.scratch_api_events.t"]
    assert r["meta_tables"] == ["iceberg.scratch_api_events.t$snapshots"]


async def test_completed_before_created_and_replay(ctx):
    created = make_trino_event("created", query_id="q1")
    done = make_trino_event("completed", query_id="q1")
    await put(ctx, done)
    seq = (await one(ctx, "q1"))["completed_seq"]
    await put(ctx, created)  # late created must not regress
    assert await put(ctx, done) is False  # replay changes nothing
    row = await one(ctx, "q1")
    assert row["state"] == "FINISHED" and row["completed_seq"] == seq
    assert await ctx.db.fetchval("SELECT count(*) FROM query_events") == 1


async def test_created_then_completed_assigns_seq_once(ctx):
    await put(ctx, make_trino_event("created", query_id="q2"))
    row = await one(ctx, "q2")
    assert row["state"] == "QUEUED" and row["completed_seq"] is None
    await put(ctx, make_trino_event("completed", query_id="q2"))
    assert (await one(ctx, "q2"))["completed_seq"] is not None  # gaps are allowed, order is not
    assert [t for t, _ in ctx.bus.published] == ["query.created", "query.completed"]


async def test_env_mapping_header(ctx):
    await put(ctx, make_trino_event(query_id="p1", environment="starkey_prod"))
    await put(ctx, make_trino_event(query_id="p2", environment="starkey_prod"), header="qa")
    assert (await one(ctx, "p1"))["env"] == "prod" and (await one(ctx, "p2"))["env"] == "qa"


async def test_http_endpoint_accepts_5mb_body_and_reads(ctx):
    events.reset_ingestor()
    app = FastAPI()
    app.state.ctx = ctx
    events.mount(app)
    big = make_trino_event(query_id="big", plan="p" * (5 * 1024 * 1024))
    worker = asyncio.create_task(events.get_ingestor().run(ctx))
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = await c.post("/api/v1/events/trino", content=json.dumps(big),
                             headers={"content-type": "application/json"})
            assert r.status_code == 202
            await events.get_ingestor().queue.join()
            assert (await one(ctx, "big"))["state"] == "FINISHED"
            plan = await ctx.db.fetchval("SELECT length(plan) FROM query_event_plans WHERE query_id='big'")
            assert plan == 2 * 1024 * 1024
            r = await c.get("/api/v1/query_events", params={"user": "alice", "limit": 10})
            body = r.json()
            assert body["total"] == 1 and "json_plan" not in body["items"][0] and "io_inputs" not in body["items"][0]
            assert (await c.get("/api/v1/query_events/", params={"q": "select 1%"})).json()["total"] == 0
            assert (await c.get("/api/v1/query_events/big")).json()["plans"]["plan"]
            assert (await c.get("/api/v1/query_events/nope")).status_code == 404
            s = (await c.get("/api/v1/query_events/stats", params={"since": "1d", "bucket": "hour"})).json()
            assert s[0]["total"] == 1 and s[0]["failed"] == 0
            assert (await c.post("/api/v1/events/trino", content="[1]",
                                 headers={"content-type": "application/json"})).status_code == 400
    finally:
        worker.cancel()


async def test_list_filters(ctx):
    await put(ctx, make_trino_event(query_id="a", client_tags=["t1"], inputs=[("iceberg.demo.x", ["c"], 1)]))
    await put(ctx, make_trino_event(query_id="b", source="starkey-internal", failure=("E", "USER_ERROR", "m")))
    app = FastAPI()
    app.state.ctx = ctx
    events.mount(app)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        get = lambda **p: c.get("/api/v1/query_events", params=p)  # noqa: E731
        assert (await get()).json()["total"] == 1
        assert (await get(internal="all")).json()["total"] == 2
        assert (await get(internal="true")).json()["items"][0]["query_id"] == "b"
        assert (await get(tag="t1")).json()["items"][0]["query_id"] == "a"
        assert (await get(table="Iceberg.Demo.X")).json()["total"] == 1
        assert (await get(internal="all", state="failed")).json()["total"] == 1
        assert (await get(since="1h", env="dev")).json()["total"] == 1
        assert (await get(since="2020-01-01T00:00:00Z", until="2020-01-02")).json()["total"] == 0


async def test_concurrent_ingest_watermark_sees_every_row_once(ctx):
    n = 200
    bodies = [make_trino_event(query_id=f"c{i:03d}", sql=f"select {i}") for i in range(n)]
    seen: list[str] = []
    done = asyncio.Event()

    async def consumer():
        while True:
            async with watermark.batch(ctx, "conc", limit=7) as rows:
                seen.extend(r["query_id"] for r in rows)
            if done.is_set() and not rows:
                return
            await asyncio.sleep(0)

    async def producer(chunk):
        for b in chunk:
            await put(ctx, b)  # separate transactions, 4 concurrent writers

    c = asyncio.create_task(consumer())
    await asyncio.gather(*(producer(bodies[k::4]) for k in range(4)))
    done.set()
    await asyncio.wait_for(c, 30)
    assert sorted(seen) == sorted(b["metadata"]["queryId"] for b in bodies)
    assert len(seen) == len(set(seen)) == n
    assert await ctx.db.fetchval("SELECT count(DISTINCT completed_seq) FROM query_events") == n


async def test_watermark_semantics(ctx):
    for i in range(5):
        await put(ctx, make_trino_event(query_id=f"w{i}"))
    await put(ctx, make_trino_event(query_id="wi", source="starkey-internal-x"))
    async with watermark.batch(ctx, "wm", limit=3) as rows:
        assert [r["query_id"] for r in rows] == ["w0", "w1", "w2"]
    assert await watermark.get(ctx, "wm") == 3
    with pytest.raises(RuntimeError):
        async with watermark.batch(ctx, "wm", limit=10) as rows:
            assert [r["query_id"] for r in rows] == ["w3", "w4"]  # internal excluded
            raise RuntimeError("boom")
    assert await watermark.get(ctx, "wm") == 3  # nothing stored on error
    async with watermark.batch(ctx, "wm", limit=10, include_internal=True, with_plans=True) as rows:
        assert [r["query_id"] for r in rows] == ["w3", "w4", "wi"] and "plan" in rows[0]
    assert await watermark.get(ctx, "wm") == 6
    await watermark.reset(ctx, "wm")
    assert await watermark.get(ctx, "wm") == 0
    await watermark.reset(ctx, "wm", 4)
    assert await watermark.get(ctx, "wm") == 4


async def test_reaper_marks_old_created_rows_unknown(ctx):
    old = datetime.now(UTC) - timedelta(hours=7)
    c = make_trino_event("created", query_id="old")
    c["createTime"] = old.strftime("%Y-%m-%dT%H:%M:%S.000000000Z")
    await put(ctx, c)
    await put(ctx, make_trino_event("created", query_id="fresh"))
    assert await events.reap_once(ctx) == 1
    r = await one(ctx, "old")
    assert r["state"] == "UNKNOWN" and r["completed_seq"] is not None
    assert (await one(ctx, "fresh"))["state"] == "QUEUED"
    async with watermark.batch(ctx, "reap") as rows:
        assert [x["query_id"] for x in rows] == ["old"]
    # a late real completion replaces UNKNOWN but keeps its seq
    await put(ctx, make_trino_event("completed", query_id="old"))
    r2 = await one(ctx, "old")
    assert r2["state"] == "FINISHED" and r2["completed_seq"] == r["completed_seq"]


async def test_retention_purges_old_rows_and_plans(ctx):
    old = datetime.now(UTC) - timedelta(days=40)
    await put(ctx, make_trino_event(query_id="ancient", end_time=old))
    await put(ctx, make_trino_event(query_id="recent"))
    assert await ctx.db.fetchval("SELECT count(*) FROM query_event_plans") == 2
    assert await events.purge_once(ctx) == 1
    assert await one(ctx, "ancient") is None and await one(ctx, "recent") is not None
    assert await ctx.db.fetchval("SELECT count(*) FROM query_event_plans") == 1
