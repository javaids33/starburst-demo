"""Against the shared stack's webhook-sink (:8099) and Mailpit (:1025/:8025); DB is a throwaway pg_db schema."""

import asyncio
import time

import httpx
import pytest

from starkey_api.features.notify import worker
from starkey_api.features.notify.service import NotifyService
from starkey_api.testing.db import make_ctx

pytestmark = [pytest.mark.integration, pytest.mark.pg_features("notify")]

SINK = "http://localhost:8099"
MAILPIT = "http://localhost:8025"


async def _up(url: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=2) as c:
            return (await c.get(url)).status_code < 500
    except httpx.HTTPError:
        return False


async def test_webhook_reaches_sink_within_5s_and_dedupes(pg_db):
    if not await _up(f"{SINK}/health"):
        pytest.skip("webhook-sink not running")
    ctx = make_ctx(db=pg_db)
    svc = NotifyService(ctx)
    name = f"notify_api_{int(time.time())}"
    ch = await svc.create_channel("sink", "webhook", {"url": f"{SINK}/hook/{name}"})
    await svc.create_route({}, "channel", channel_id=ch["id"])
    task = asyncio.create_task(worker.run(ctx))
    try:
        t0 = time.monotonic()
        await svc.send("run_failed", "Integration hello", "b", "critical", fqn="a.b.c", dedup_key=f"{name}:1")
        await svc.send("run_failed", "Integration hello", "b", "critical", fqn="a.b.c", dedup_key=f"{name}:1")
        got: list = []
        async with httpx.AsyncClient() as c:
            while time.monotonic() - t0 < 5 and not got:
                got = (await c.get(f"{SINK}/messages", params={"channel": name})).json()
                got = got if isinstance(got, list) else got.get("items", [])
                await asyncio.sleep(0.2)
            await asyncio.sleep(1.5)
            final = (await c.get(f"{SINK}/messages", params={"channel": name})).json()
            final = final if isinstance(final, list) else final.get("items", [])
        assert got, "webhook did not reach the sink within 5s"
        assert len(final) == 1, "identical dedup_keys must deliver once"
    finally:
        task.cancel()


async def test_email_lands_in_mailpit(pg_db):
    if not await _up(f"{MAILPIT}/api/v1/info"):
        pytest.skip("mailpit not running")
    ctx = make_ctx(db=pg_db, smtp_host="localhost", smtp_port=1025)
    svc = NotifyService(ctx)
    subject = f"notify-api-{int(time.time())}"
    ch = await svc.create_channel("mail", "email", {"recipients": ["ops@example.com"]})
    await svc.create_route({}, "channel", channel_id=ch["id"])
    await svc.send("run_failed", subject, "body", "critical", fqn="a.b.c")
    assert await worker.process_due(ctx) == 1
    async with httpx.AsyncClient() as c:
        msgs = (await c.get(f"{MAILPIT}/api/v1/search", params={"query": subject})).json()
    assert msgs["messages_count"] >= 1
    await pg_db.fetchval("SELECT 1")
