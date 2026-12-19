"""Rollout engine on real Postgres with stubbed catalogs_admin/trino/incidents; real connector_health for USER_ERROR."""

from datetime import UTC, datetime, timedelta

import pytest

from console_api.core.trino import QueryResult, TrinoError
from console_api.features.catalog_rollout.service import RolloutEngine, RolloutError
from console_api.features.catalog_rollout.worker import tick
from console_api.features.catalogs_admin.service import CatalogError
from console_api.features.connector_health.service import ConnectorHealthService
from console_api.testing.db import app_client, make_ctx

T0 = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)
FEATS = ("catalog_rollout", "connector_health")


class FakeAdmin:
    def __init__(self, fail_create=False, fail_update=False):
        self.version = 3
        self.calls: list[tuple] = []
        self.fail_create, self.fail_update = fail_create, fail_update
        self.live_props = {"connection-url": "jdbc:a", "connection-password": "old-secret"}
        self.secrets: dict[str, str] = {}

    async def get_definition(self, name, redacted=True):
        if name.endswith("__canary") or name != "pg1":
            raise CatalogError(404, "not managed")
        return {"name": name, "connector": "postgresql", "current_version": self.version,
                "desired_state": "active", "properties": dict(self.live_props)}

    async def store_secret(self, ref, value):
        self.secrets[ref] = value
        return 1

    async def create(self, name, connector, props, actor, note=None):
        self.calls.append(("create", name, dict(props)))
        if self.fail_create:
            raise CatalogError(400, "create failed: Invalid JDBC URL")

    async def delete(self, name, confirm, actor):
        self.calls.append(("delete", name))
        if not any(c[0] == "create" and c[1] == name for c in self.calls):
            raise CatalogError(404, "nope")

    async def update(self, name, props, actor, note=None):
        self.calls.append(("update", name, dict(props)))
        if self.fail_update:
            raise CatalogError(400, "update failed, previous restored")
        self.version += 1
        return {"name": name, "current_version": self.version}

    async def rollback(self, name, version, actor):
        self.calls.append(("rollback", name, version))
        self.version += 1
        return {"name": name, "current_version": self.version}

    def kinds(self):
        return [c[0] for c in self.calls]


class FakeIncidents:
    def __init__(self):
        self.opened = []

    async def open(self, **kw):
        self.opened.append(kw)
        return kw


class FakeHealth:
    def __init__(self, sample=None, base=None):
        self.sample = sample or {"queries": 50, "rate": 0.0, "p95_wall_s": 1.0}
        self.base = base or {"queries": 50, "rate": 0.0, "p95_wall_s": 1.0}
        self.calls = []

    async def error_rate(self, catalog, since, until):
        self.calls.append((since, until))
        return self.sample if len(self.calls) % 2 == 1 else self.base


class StubTrino:
    def __init__(self, bad_substr=None):
        self.bad = bad_substr
        self.sql = []

    async def execute(self, sql, **kw):
        self.sql.append(sql)
        if self.bad and self.bad in sql:
            return QueryResult(state="FAILED", error=TrinoError("boom", "X", "EXTERNAL"))
        return QueryResult(state="FINISHED")


def reg(ctx, admin, inc, health=None):
    ctx.registry.register("service", "catalogs_admin", admin)
    ctx.registry.register("service", "incidents", inc)
    ctx.registry.register("service", "connector_health", health or FakeHealth())


def build(pg_db, admin=None, health=None, trino=None):
    ctx = make_ctx(db=pg_db, trino=trino or StubTrino())
    admin = admin or FakeAdmin()
    inc = FakeIncidents()
    ctx.registry.register("service", "catalogs_admin", admin)
    ctx.registry.register("service", "incidents", inc)
    if health is not False:
        ctx.registry.register("service", "connector_health", health or FakeHealth())
    return ctx, admin, inc


POLICY = {"probe_sql": ["SELECT 1 FROM {catalog}.information_schema.tables"], "probe_interval_s": 30,
          "watch_minutes": 2, "min_samples": 5}
PROPS = {"connection-url": "jdbc:b", "connection-password": "NEW-SECRET-123"}


@pytest.mark.pg_features(*FEATS)
async def test_success_path_and_secret_handling(pg_db):
    ctx, admin, inc = build(pg_db)
    eng = RolloutEngine(ctx)
    run = await eng.create("pg1", PROPS, POLICY, "alice")
    assert run["from_version"] == 3 and run["state"] == "planned"
    assert "NEW-SECRET-123" not in str(run) and run["props"]["connection-password"] == "****"
    stored = await pg_db.fetchval("SELECT props::text FROM catalog_rollout_runs WHERE id = %s", run["id"])
    assert "NEW-SECRET-123" not in stored
    assert list(admin.secrets.values()) == ["NEW-SECRET-123"]

    assert await eng.step(run["id"], T0) == "watching"
    # canary created with overlay of live props + new props, then dropped after promotion
    create = next(c for c in admin.calls if c[0] == "create")
    assert create[1] == "pg1__canary" and create[2]["connection-url"] == "jdbc:b"
    assert create[2]["connection-password"] == {"$secret_ref": f"catalog_rollout.{run['id']}.connection-password"}
    assert admin.kinds().index("update") > admin.kinds().index("create")
    assert admin.kinds().count("rollback") == 0

    assert await eng.step(run["id"], T0 + timedelta(seconds=10)) == "watching"  # inside probe interval: no-op
    assert await eng.step(run["id"], T0 + timedelta(seconds=60)) == "watching"
    assert await eng.step(run["id"], T0 + timedelta(seconds=125)) == "succeeded"
    got = await eng.get(run["id"], with_checks=True)
    assert got["to_version"] == 4 and got["finished_at"] is not None
    assert {c["phase"] for c in got["checks"]} == {"canary", "promoting", "watching"}
    assert not inc.opened and "rollback" not in admin.kinds()


@pytest.mark.pg_features(*FEATS)
async def test_failing_canary_never_touches_live(pg_db):
    for admin, trino in ((FakeAdmin(fail_create=True), None), (FakeAdmin(), StubTrino(bad_substr="pg1__canary"))):
        ctx, admin, inc = build(pg_db, admin=admin, trino=trino)
        eng = RolloutEngine(ctx)
        run = await eng.create("pg1", PROPS, POLICY, "alice")
        assert await eng.step(run["id"], T0) == "failed"
        assert "update" not in admin.kinds() and "rollback" not in admin.kinds()
        assert admin.version == 3
        if trino:
            assert "delete" in admin.kinds()  # canary dropped
        row = await eng.get(run["id"])
        assert row["state"] == "failed" and row["reason"]
        # a finished run frees the catalog for another rollout
        await eng.create("pg1", PROPS, POLICY, "alice")
        await pg_db.execute("DELETE FROM catalog_rollout_runs")


@pytest.mark.pg_features(*FEATS)
async def test_promotion_failure_marks_failed(pg_db):
    ctx, admin, inc = build(pg_db, admin=FakeAdmin(fail_update=True))
    eng = RolloutEngine(ctx)
    run = await eng.create("pg1", PROPS, POLICY, "alice")
    assert await eng.step(run["id"], T0) == "failed"
    assert "rollback" not in admin.kinds() and admin.kinds().count("delete") >= 1


@pytest.mark.pg_features(*FEATS)
async def test_breach_rolls_back_and_opens_incident(pg_db):
    health = FakeHealth(sample={"queries": 40, "rate": 0.4, "p95_wall_s": 1.0})
    ctx, admin, inc = build(pg_db, health=health)
    eng = RolloutEngine(ctx)
    run = await eng.create("pg1", PROPS, POLICY, "alice")
    await eng.step(run["id"], T0)
    assert await eng.step(run["id"], T0 + timedelta(seconds=40)) == "rolled_back"
    assert ("rollback", "pg1", 3) in admin.calls
    row = await eng.get(run["id"])
    assert "error rate" in row["reason"]
    assert len(inc.opened) == 1
    o = inc.opened[0]
    assert o["kind"] == "run_failed" and o["fqn"] == "pg1" and o["title"] == "catalog rollout rolled back"


@pytest.mark.pg_features(*FEATS)
async def test_probe_failure_while_watching_rolls_back(pg_db):
    trino = StubTrino()
    ctx, admin, inc = build(pg_db, trino=trino)
    eng = RolloutEngine(ctx)
    run = await eng.create("pg1", PROPS, POLICY, "alice")
    await eng.step(run["id"], T0)
    trino.bad = "pg1"
    assert await eng.step(run["id"], T0 + timedelta(seconds=40)) == "rolled_back"
    assert ("rollback", "pg1", 3) in admin.calls


@pytest.mark.pg_features(*FEATS)
async def test_resume_after_restart_and_worker_tick(pg_db):
    ctx, admin, inc = build(pg_db)
    run = await RolloutEngine(ctx).create("pg1", PROPS, POLICY, "alice")
    assert await RolloutEngine(ctx).step(run["id"], T0) == "watching"
    # "restart": brand-new engine/ctx objects, same database; the worker tick finishes the job
    ctx2, admin2, inc2 = build(pg_db, admin=admin)
    await pg_db.execute(
        "UPDATE catalog_rollout_runs SET phase_started_at = now() - interval '10 minutes', "
        "last_check_at = now() - interval '5 minutes' WHERE id = %s", run["id"])
    assert await tick(ctx2) == 1
    assert (await RolloutEngine(ctx2).get(run["id"]))["state"] == "succeeded"
    assert await tick(ctx2) == 0


@pytest.mark.pg_features(*FEATS)
async def test_resume_mid_canary_does_not_double_promote(pg_db):
    ctx, admin, inc = build(pg_db)
    eng = RolloutEngine(ctx)
    run = await eng.create("pg1", PROPS, POLICY, "alice")
    # crashed right after update() but before to_version was persisted
    await pg_db.execute("UPDATE catalog_rollout_runs SET state = 'promoting' WHERE id = %s", run["id"])
    admin.version = 4
    assert await eng.step(run["id"], T0) == "watching"
    assert "update" not in admin.kinds()
    assert (await eng.get(run["id"]))["to_version"] == 4


@pytest.mark.pg_features(*FEATS)
async def test_user_errors_excluded_external_errors_roll_back(pg_db):
    ctx = make_ctx(db=pg_db, trino=StubTrino())
    admin, inc = FakeAdmin(), FakeIncidents()
    ctx.registry.register("service", "catalogs_admin", admin)
    ctx.registry.register("service", "incidents", inc)
    ctx.registry.register("service", "connector_health", ConnectorHealthService(ctx))
    eng = RolloutEngine(ctx)
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    run = await eng.create("pg1", PROPS, {**POLICY, "watch_minutes": 5}, "alice")
    await eng.step(run["id"], now - timedelta(minutes=3))  # watching started 3 minutes ago
    bucket = now - timedelta(minutes=2)
    await pg_db.execute(
        "INSERT INTO connector_health_stats (catalog, bucket_start, queries, failures_external, failures_user) "
        "VALUES ('pg1', %s, 100, 0, 90)", bucket)
    assert await eng.step(run["id"], now) == "watching"  # 90% USER_ERROR failures: ignored
    await pg_db.execute("UPDATE connector_health_stats SET failures_external = 30 WHERE catalog = 'pg1'")
    assert await eng.step(run["id"], now + timedelta(seconds=40)) == "rolled_back"
    assert ("rollback", "pg1", 3) in admin.calls


@pytest.mark.pg_features(*FEATS)
async def test_api_admin_guard_abort_rollback_and_conflicts(pg_db):
    ctx, admin, inc = build(pg_db)
    body = {"catalog": "pg1", "properties": PROPS, "policy": POLICY}
    feats = ["catalogs_admin", "connector_health", "incidents", "catalog_rollout"]
    async with app_client(feats, ctx=ctx, user="bob", run_migrations=False) as c:
        reg(ctx, admin, inc)
        assert (await c.post("/api/v1/catalog_rollout/rollouts", json=body)).status_code == 403
        assert (await c.get("/api/v1/catalog_rollout/rollouts")).status_code == 403
    ctx.settings.admins = "alice"
    async with app_client(feats, ctx=ctx, user="alice", run_migrations=False) as c:
        reg(ctx, admin, inc)
        r = await c.post("/api/v1/catalog_rollout/rollouts", json=body)
        assert r.status_code == 200, r.text
        rid = r.json()["id"]
        assert "NEW-SECRET-123" not in r.text
        assert (await c.post("/api/v1/catalog_rollout/rollouts", json=body)).status_code == 409
        assert (await c.post("/api/v1/catalog_rollout/rollouts", json={**body, "catalog": "nope"})).status_code == 404
        assert (await c.post(f"/api/v1/catalog_rollout/rollouts/{rid}/rollback")).status_code == 409  # planned
        listing = (await c.get("/api/v1/catalog_rollout/rollouts/")).json()
        assert listing["total"] == 1 and listing["items"][0]["id"] == rid
        r = await c.post(f"/api/v1/catalog_rollout/rollouts/{rid}/abort")
        assert r.json()["state"] == "aborted"
        assert (await c.post(f"/api/v1/catalog_rollout/rollouts/{rid}/abort")).status_code == 409
        assert (await c.get("/api/v1/catalog_rollout/rollouts/9999")).status_code == 404

        # a succeeded rollout can be rolled back manually
        r2 = (await c.post("/api/v1/catalog_rollout/rollouts", json=body)).json()
        eng = RolloutEngine(ctx)
        await eng.step(r2["id"], T0)
        await pg_db.execute("UPDATE catalog_rollout_runs SET state = 'succeeded' WHERE id = %s", r2["id"])
        r = await c.post(f"/api/v1/catalog_rollout/rollouts/{r2['id']}/rollback")
        assert r.json()["state"] == "rolled_back" and ("rollback", "pg1", 3) in admin.calls
        assert not inc.opened  # manual rollback is not an incident


def test_rollout_error_carries_status():
    assert RolloutError(409, "x").status == 409


@pytest.mark.pg_features(*FEATS)
async def test_promotion_sends_live_props_merged_with_delta(pg_db):
    """update() replaces the whole non-secret set, so a partial rollout must carry the live properties along."""
    ctx, admin, _ = build(pg_db)
    eng = RolloutEngine(ctx)
    run = await eng.create("pg1", {"case-insensitive-name-matching": "true"}, POLICY, "alice")
    assert await eng.step(run["id"], T0) == "watching"
    upd = next(c for c in admin.calls if c[0] == "update")
    assert upd[2] == {**admin.live_props, "case-insensitive-name-matching": "true"}


@pytest.mark.pg_features(*FEATS)
async def test_baseline_window_excludes_promotion_minute(pg_db):
    health = FakeHealth()
    ctx, admin, inc = build(pg_db, health=health)
    eng = RolloutEngine(ctx)
    run = await eng.create("pg1", PROPS, POLICY, "alice")
    t = T0.replace(second=30)
    assert await eng.step(run["id"], t) == "watching"
    await eng.step(run["id"], t + timedelta(seconds=40))
    (s_since, s_until), (b_since, b_until) = health.calls[-2:]
    minute = (await eng.get(run["id"]))["phase_started_at"].replace(second=0, microsecond=0)
    assert b_until == minute  # baseline stops before the minute bucket the sample window includes
    assert b_until <= s_since.replace(second=0, microsecond=0)
