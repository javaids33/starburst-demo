"""NotifyService + worker + router on a real Postgres schema (pg_db). Teams/gov_tags are GOLDEN-contract fakes."""

import json

import httpx
import pytest

from console_api.core.bundles import PlanItem
from console_api.features.gov_tags.contract import GOLDEN_INHERITANCE
from console_api.features.gov_tags.service import resolve_effective
from console_api.features.notify import startup, worker
from console_api.features.notify.bundle import CHANNELS_PATH, ROUTES_PATH, NotifyBundleProvider
from console_api.features.notify.service import NotifyService
from console_api.features.teams.contract import GOLDEN_RESOLUTION
from console_api.testing.db import app_client, make_ctx

pytestmark = pytest.mark.pg_features("notify")

CASE = next(
    c for c in GOLDEN_INHERITANCE if c["name"] == "per-field override"
)  # owner bob, team data-eng, oncall pager-a


class FakeGovTags:
    """effective_contacts via the real inheritance function over golden-contract rows."""

    def __init__(self, contacts, defaults=None):
        self.contacts, self.defaults = contacts, defaults or {}

    async def effective_contacts(self, fqn):
        return resolve_effective(fqn, self.contacts, self.defaults)

    async def effective_tags(self, fqn):
        return {"tier": {"value": "gold"}}


class FakeTeams:
    def __init__(self, members):
        self._members = members

    async def members(self, team):
        return [{"user_name": u, "role": "viewer"} for u in self._members.get(team, [])]


def test_golden_contracts_are_importable():
    assert GOLDEN_INHERITANCE and GOLDEN_RESOLUTION


@pytest.fixture
async def env(pg_db):
    ctx = make_ctx(db=pg_db)
    ctx.registry.register("service", "gov_tags", FakeGovTags(CASE["contacts"]))
    ctx.registry.register("service", "teams", FakeTeams({"data-eng": ["alice", "bob"], "finance": ["carol"]}))
    return ctx, NotifyService(ctx)


def ok_client(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url), json.loads(request.content)))
        return httpx.Response(200)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def two_team_setup(svc):
    a = await svc.create_channel("a-hook", "webhook", {"url": "http://a.test/hook"}, team="data-eng")
    b = await svc.create_channel("b-hook", "webhook", {"url": "http://b.test/hook"}, team="finance")
    await svc.ensure_team_channel("data-eng")
    await svc.create_route({"kinds": ["run_failed"]}, "owner", priority=10)
    return a, b


async def test_owner_route_delivers_to_owning_team_only(env):
    ctx, svc = env
    a, b = await two_team_setup(svc)
    ids = await svc.send("run_failed", "Job failed", "boom", "critical", fqn="iceberg.demo.t", dedup_key="k1")
    assert ids
    calls: list = []
    async with ok_client(calls) as client:
        await worker.process_due(ctx, client)
    urls = [u for u, _ in calls]
    assert urls == ["http://a.test/hook"]  # team B never sees it
    inbox_bob = await svc.list_inbox("bob")
    assert inbox_bob["total"] == 1  # owner inbox + team inapp channel, deduped per user
    assert (await svc.list_inbox("alice"))["total"] == 1  # team inapp channel fans out to members
    assert (await svc.list_inbox("carol"))["total"] == 0


async def test_simulate_trace_is_ordered(env):
    ctx, svc = env
    await two_team_setup(svc)
    await svc.create_route({"kinds": ["other"]}, "team", priority=5)
    await svc.create_route({"kinds": ["run_failed"], "severity_min": "critical"}, "team", priority=20)
    tr = await svc.resolve("iceberg.demo.t", "run_failed", "warning")
    routes = [s for s in tr["steps"] if s["step"] == "route"]
    assert [r["priority"] for r in routes] == [5, 10]  # sorted by priority, stops at first match
    assert [r["matched"] for r in routes] == [False, True]
    assert tr["route_id"] is not None
    target = next(s for s in tr["steps"] if s["step"] == "target")
    assert target["team"] == "data-eng" and target["owner"] == "bob"
    assert [d["channel"] for d in tr["deliveries"][:2]] == ["a-hook", "team:data-eng"]  # webhook before inapp


async def test_dedupe_delivers_once_and_throttle_window(env):
    ctx, svc = env
    await two_team_setup(svc)
    first = await svc.send("run_failed", "t", "b", "critical", fqn="iceberg.demo.t", dedup_key="same")
    second = await svc.send("run_failed", "t", "b", "critical", fqn="iceberg.demo.t", dedup_key="same")
    other = await svc.send("run_failed", "t", "b", "critical", fqn="iceberg.demo.t", dedup_key="different")
    rows = {r["id"]: r["status"] for r in (await svc.list_outbox(limit=100))["items"]}
    assert all(rows[i] == "pending" for i in first)
    assert all(rows[i] == "suppressed" for i in second)
    assert all(rows[i] == "pending" for i in other)
    # outside the throttle window the same key delivers again
    await ctx.db.execute("UPDATE notify_outbox SET created_at = now() - interval '31 minutes'")
    third = await svc.send("run_failed", "t", "b", "critical", fqn="iceberg.demo.t", dedup_key="same")
    assert {r["status"] for r in (await svc.list_outbox(limit=100))["items"] if r["id"] in third} == {"pending"}


async def test_failing_endpoint_dies_after_five_attempts(env):
    ctx, svc = env
    await svc.create_channel("bad", "webhook", {"url": "http://bad.test/hook"})
    await svc.create_route({}, "channel", channel_id=(await svc.channel_by_name("bad"))["id"])
    (oid,) = await svc.send("x", "t", "b", "warning", dedup_key="d")
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    async with client:
        for attempt in range(1, 6):
            assert await worker.process_due(ctx, client) == 1
            row = await ctx.db.fetchrow("SELECT * FROM notify_outbox WHERE id = %s", oid)
            assert row["attempts"] == attempt
            if attempt < 5:
                assert row["status"] == "failed"
                assert await worker.process_due(ctx, client) == 0  # backed off, not due yet
                await ctx.db.execute("UPDATE notify_outbox SET next_attempt_at = now()")
    assert row["status"] == "dead" and "503" in row["last_error"]
    assert await worker.process_due(ctx, client) == 0


async def test_fallback_chain_and_default_channel(env, monkeypatch):
    ctx, svc = env
    # No routes at all: oncall person from contacts, inbox only
    tr = await svc.resolve("iceberg.demo.t", "anything", "info")
    assert tr["deliveries"][0]["recipient"] == "pager-a" and tr["deliveries"][0]["via"] == "fallback:oncall"
    # nothing known about the object: default channel
    await svc.create_channel("default", "webhook", {"url": "http://d.test/hook"})
    tr = await svc.resolve("nowhere.x.y", "anything", "info")
    assert [d["channel"] for d in tr["deliveries"]] == ["default"]
    assert tr["steps"][-1]["step"] == "default_channel"


async def test_explicit_recipients_override_routes(env):
    ctx, svc = env
    await two_team_setup(svc)
    ids = await svc.send("run_failed", "t", "b", "critical", fqn="iceberg.demo.t", recipients=["dave", "team:finance"])
    rows = (await svc.list_outbox())["items"]
    got = {(r["recipient"], r["channel"]) for r in rows if r["id"] in ids}
    assert got == {("dave", None), (None, "b-hook")}


async def test_send_never_raises(env):
    ctx, svc = env
    ctx.db = None  # broken db
    assert await svc.send("x", "t") == []


async def test_team_changed_creates_and_removes_auto_channel(env):
    ctx, svc = env
    await startup(ctx)
    await ctx.bus.start()
    try:
        ctx.bus.publish("team.changed", {"team": "ops", "action": "create"})
        for _ in range(50):
            if await svc.channel_by_name("team:ops"):
                break
            import asyncio

            await asyncio.sleep(0.05)
        ch = await svc.channel_by_name("team:ops")
        assert ch and ch["auto"] and ch["type"] == "inapp" and ch["team"] == "ops"
        ctx.bus.publish("team.changed", {"team": "ops", "action": "delete"})
        for _ in range(50):
            if not await svc.channel_by_name("team:ops"):
                break
            await asyncio.sleep(0.05)
        assert await svc.channel_by_name("team:ops") is None
    finally:
        await ctx.bus.stop()


async def test_incident_opened_and_resolved_send_with_dedup(env):
    import asyncio

    ctx, svc = env
    await two_team_setup(svc)
    await startup(ctx)
    await ctx.bus.start()
    try:
        inc = {
            "id": 7,
            "kind": "run_failed",
            "title": "Job x failed",
            "severity": "critical",
            "fqn": "iceberg.demo.t",
            "detail": {"message": "boom"},
        }
        ctx.bus.publish("incident.opened", inc)
        ctx.bus.publish("incident.opened", inc)  # replay: deduped
        ctx.bus.publish("incident.resolved", {**inc, "resolution": "fixed"})
        for _ in range(60):
            rows = (await svc.list_outbox(limit=100))["items"]
            if any("Resolved" in r["payload"]["title"] for r in rows) and any(
                r["status"] == "suppressed" for r in rows
            ):
                break
            await asyncio.sleep(0.05)
        rows = (await svc.list_outbox(limit=100))["items"]
        opened = [r for r in rows if r["dedup_key"] == "incident:7"]
        assert {r["status"] for r in opened} == {"pending", "suppressed"}
        resolved = [r for r in rows if r["dedup_key"] == "incident:7:resolved"]
        assert resolved and all(r["payload"]["severity"] == "info" for r in resolved)
        assert opened[0]["payload"]["link"] == "/observability/incidents?id=7"
    finally:
        await ctx.bus.stop()


async def test_api_admin_guard_masking_and_inbox(pg_db):
    ctx = make_ctx(db=pg_db, admins="root")
    async with app_client(["notify"], ctx=ctx, user="root") as admin_c:
        r = await admin_c.post(
            "/api/v1/notify/channels", json={"name": "w", "type": "webhook", "config": {"url": "http://x.test/s3cret"}}
        )
        assert r.status_code == 201 and r.json()["config"]["url"] == "***" and "s3cret" not in r.text
        cid = r.json()["id"]
        r = await admin_c.put(f"/api/v1/notify/channels/{cid}", json={"config": {"url": "***"}})
        assert r.status_code == 200
        stored = await pg_db.fetchval("SELECT config->>'url' FROM notify_channels WHERE id = %s", cid)
        assert stored == "http://x.test/s3cret"
        assert (await admin_c.get("/api/v1/notify/channels")).json()["total"] == 1
        assert (await admin_c.get("/api/v1/notify")).status_code == 200
        assert (await admin_c.get("/api/v1/notify/")).status_code == 200
        r = await admin_c.post(
            "/api/v1/notify/routes", json={"target": "channel", "channel_id": cid, "match": {"kinds": ["k"]}}
        )
        assert r.status_code == 201
        r = await admin_c.post("/api/v1/notify/routes", json={"target": "channel", "channel_id": 9999})
        assert r.status_code == 404
        r = await admin_c.post("/api/v1/notify/simulate", json={"fqn": "a.b.c", "kind": "k", "severity": "info"})
        assert r.status_code == 200 and r.json()["steps"][0]["matched"] is True
    async with app_client(["notify"], ctx=ctx, user="eve") as c:
        assert (await c.post("/api/v1/notify/channels", json={"name": "z", "type": "inapp"})).status_code == 403
        assert (await c.delete("/api/v1/notify/routes/1")).status_code == 403
        await NotifyService(ctx).add_inbox("eve", "hi", "body", None, "info", None)
        await NotifyService(ctx).add_inbox("mallory", "private", "body", None, "info", None)
        assert (await c.get("/api/v1/notify/inbox/count")).json() == {"unread": 1}
        items = (await c.get("/api/v1/notify/inbox?unread=true")).json()
        assert items["total"] == 1 and items["items"][0]["title"] == "hi"
        await NotifyService(ctx).add_inbox("eve", "Resolved: x", "ok", None, "info", None)
        assert (await c.get("/api/v1/notify/inbox/count")).json() == {"unread": 1}  # recovery stored as read
        assert (await c.post(f"/api/v1/notify/inbox/{items['items'][0]['id']}/read")).status_code == 200
        assert (await c.get("/api/v1/notify/inbox/count")).json() == {"unread": 0}
        assert (await c.get("/api/v1/notify/outbox?status=pending")).status_code == 200


async def test_webhook_allowlist_enforced_on_create(pg_db):
    ctx = make_ctx(db=pg_db, admins="root", webhook_allowlist="*.corp.local")
    async with app_client(["notify"], ctx=ctx, user="root") as c:
        bad = await c.post(
            "/api/v1/notify/channels", json={"name": "w", "type": "webhook", "config": {"url": "http://evil.com/x"}}
        )
        assert bad.status_code == 422
        good = await c.post(
            "/api/v1/notify/channels", json={"name": "w", "type": "webhook", "config": {"url": "http://h.corp.local/x"}}
        )
        assert good.status_code == 201


async def test_bundle_export_uses_secret_refs_and_roundtrips(env):
    ctx, svc = env
    await svc.create_channel("pager", "webhook", {"url": "http://p.test/secret-token"}, team="data-eng")
    await svc.ensure_team_channel("data-eng")  # auto channels are not exported
    await svc.create_route(
        {"kinds": ["run_failed"]}, "channel", channel_id=(await svc.channel_by_name("pager"))["id"], priority=7
    )
    prov = NotifyBundleProvider()
    files = {f.path: f.content for f in await prov.export(ctx, None)}
    assert "secret-token" not in files[CHANNELS_PATH].decode()
    chans = json.loads(files[CHANNELS_PATH])
    assert [c["name"] for c in chans] == ["pager"]
    assert chans[0]["config"]["url"] == {"$secret_ref": "notify.pager.url"}
    routes = json.loads(files[ROUTES_PATH])
    assert routes[0]["channel"] == "pager" and "channel_id" not in routes[0]
    plan = await prov.plan(ctx, files)
    assert {i.action for i in plan} == {"noop"}
    # new environment: empty db apart from nothing -> create; url secret missing -> channel stays disabled
    await ctx.db.execute("DELETE FROM notify_routes")
    await ctx.db.execute("DELETE FROM notify_channels WHERE name = 'pager'")
    plan = await prov.plan(ctx, files)
    assert [(i.kind, i.action) for i in plan] == [("channel", "create"), ("route", "create")]
    assert plan[0].needs_secrets == ["notify.pager.url"]
    for item in plan:
        assert (await prov.apply(ctx, item)).status == "ok"
    created = await svc.channel_by_name("pager")
    assert created["enabled"] is False and "url" not in created["config"]
    assert len(await svc.list_routes()) == 1
    # a route to a channel missing from the bundle is blocked
    bad = {ROUTES_PATH: json.dumps([{"target": "channel", "channel": "ghost"}]).encode()}
    assert (await prov.plan(ctx, bad))[0].action == "blocked"
    assert isinstance(plan[0], PlanItem)


async def test_registry_names(env):
    ctx, _ = env
    await startup(ctx)
    assert ctx.registry.service("notify") is not None
    assert ctx.registry.get("bundle_provider", "notify").order == 80
