"""Breach/incident lifecycle on real Postgres with a fake clock and a fake freshness service."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from console_api.features.freshness_sla.bundle import FreshnessSlaBundleProvider
from console_api.features.freshness_sla.service import FreshnessSlaService
from console_api.features.incidents.service import IncidentsService
from console_api.testing import make_ctx

pytestmark = pytest.mark.pg_features("freshness", "incidents", "freshness_sla")
T0 = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)


class FakeFresh:
    def __init__(self):
        self.ts: dict[str, datetime | None] = {}

    async def get(self, fqn):
        return {"last_data_change_at": self.ts.get(fqn)} if fqn in self.ts else None


def setup(pg_db):
    ctx = make_ctx(db=pg_db)
    fresh = FakeFresh()
    ctx.registry.register("service", "freshness", fresh)
    ctx.registry.register("service", "incidents", IncidentsService(ctx))
    events = []
    ctx.bus.on("incident.opened")(lambda e: events.append(("opened", e)))
    return ctx, fresh, events


async def open_incidents(db):
    return await db.fetch("SELECT * FROM incidents_incidents WHERE kind = 'sla_breach' AND status <> 'resolved'")


async def test_max_age_breach_once_then_recover(pg_db):
    ctx, fresh, _ = setup(pg_db)
    svc = FreshnessSlaService(ctx)
    sla = await svc.create_sla({"fqn": "iceberg.demo.t", "kind": "max_age", "max_age_minutes": 1})
    fresh.ts["iceberg.demo.t"] = T0
    assert (await svc.evaluate_sla(sla, T0 + timedelta(seconds=30)))["state"] == "ok"
    assert (await svc.evaluate_sla(sla, T0 + timedelta(seconds=61)))["state"] == "breached"
    for i in range(3):  # repeated evaluations: still exactly one breach and one incident
        await svc.evaluate_sla(sla, T0 + timedelta(seconds=70 + i * 60))
    assert len(await svc.breaches("iceberg.demo.t")) == 1
    inc = await open_incidents(pg_db)
    assert len(inc) == 1 and inc[0]["dedup_key"] == "sla:iceberg.demo.t" and inc[0]["fqn"] == "iceberg.demo.t"
    st = (await svc.status())[0]
    assert st["state"] == "breached" and st["breached_since"] == T0 + timedelta(seconds=61)
    # INSERT happens -> recovery resolves breach + incident
    fresh.ts["iceberg.demo.t"] = T0 + timedelta(minutes=5)
    assert (await svc.evaluate_sla(sla, T0 + timedelta(minutes=5, seconds=1)))["state"] == "ok"
    b = await svc.breaches("iceberg.demo.t")
    assert len(b) == 1 and b[0]["resolved_at"] is not None
    assert await open_incidents(pg_db) == []
    assert (await svc.status())[0]["breached_since"] is None
    # a later breach is a new breach row and a new incident
    await svc.evaluate_sla(sla, T0 + timedelta(minutes=7))
    assert len(await svc.breaches("iceberg.demo.t")) == 2
    assert len(await open_incidents(pg_db)) == 1


async def test_daily_by_acceptance_and_dst_day(pg_db):
    ctx, fresh, _ = setup(pg_db)
    svc = FreshnessSlaService(ctx)
    ny = ZoneInfo("America/New_York")
    sla = await svc.create_sla(
        {"fqn": "iceberg.demo.d", "kind": "daily_by", "deadline_time": "06:00", "tz": "America/New_York"}
    )
    # DST spring-forward day 2026-03-08
    now = datetime(2026, 3, 8, 6, 10, tzinfo=ny)
    fresh.ts["iceberg.demo.d"] = datetime(2026, 3, 7, 8, 0, tzinfo=ny)
    assert (await svc.evaluate_sla(sla, now))["state"] == "breached"
    await svc.evaluate_sla(sla, now + timedelta(minutes=1))
    assert len(await svc.breaches()) == 1 and len(await open_incidents(pg_db)) == 1
    fresh.ts["iceberg.demo.d"] = datetime(2026, 3, 8, 5, 30, tzinfo=ny)
    assert (await svc.evaluate_sla(sla, now + timedelta(minutes=2)))["state"] == "ok"
    assert await open_incidents(pg_db) == []


async def test_disable_delete_resolves_and_unknown(pg_db):
    ctx, fresh, _ = setup(pg_db)
    svc = FreshnessSlaService(ctx)
    sla = await svc.create_sla({"fqn": "iceberg.demo.u", "kind": "max_age", "max_age_minutes": 1})
    assert (await svc.evaluate_sla(sla, T0))["state"] == "unknown"  # never seen
    fresh.ts["iceberg.demo.u"] = T0 - timedelta(hours=1)
    await svc.evaluate_sla(sla, T0)
    assert len(await open_incidents(pg_db)) == 1
    await svc.update_sla(sla["id"], {"enabled": False})
    await svc.evaluate_sla((await svc.get_sla(sla["id"])), T0)
    assert await open_incidents(pg_db) == []
    assert await svc.delete_sla(sla["id"]) and await svc.list_slas() == []


async def test_bundle_roundtrip(pg_db):
    ctx, _, _ = setup(pg_db)
    svc = FreshnessSlaService(ctx)
    await svc.create_sla({"fqn": "iceberg.demo.b", "kind": "daily_by", "deadline_time": "06:00", "tz": "UTC"})
    prov = FreshnessSlaBundleProvider()
    files = {f.path: f.content for f in await prov.export(ctx, None)}
    assert [i.action for i in await prov.plan(ctx, files)] == ["noop"]
    await svc.delete_sla((await svc.list_slas())[0]["id"])
    items = await prov.plan(ctx, files)
    assert [i.action for i in items] == ["create"]
    assert (await prov.apply(ctx, items[0])).status == "ok"
    assert [i.action for i in await prov.plan(ctx, files)] == ["noop"]
