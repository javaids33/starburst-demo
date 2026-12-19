"""Unit tests (FakeDb, no Postgres): registration, token auth, heartbeat upserts, status rule with a frozen clock."""

from datetime import UTC, datetime, timedelta

from starkey_api.features.pod_registry.service import (
    PodRegistryService,
    hash_token,
    status_for,
)
from starkey_api.testing.db import FakeDb, app_client, make_ctx

T0 = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)
POD = "7b1e3c52-9d1a-4f3e-8a57-2c6f0e9d1a11"
TOKEN = "known-token-for-tests"
PREFIX = "/api/v1/pod_registry"


def _db(extra_pod_rows=None) -> FakeDb:
    def pod_row(sql, args):
        if args and args[0] == POD:
            return [{"pod_id": POD, "token_sha256": hash_token(TOKEN), "heartbeat_interval_s": 15}]
        return []

    return (
        FakeDb()
        .when(r"token_sha256, heartbeat_interval_s FROM pod_registry_pods", pod_row)
        .when(
            r"FROM pod_registry_v WHERE pod_id",
            lambda sql, args: [{"pod_id": POD, "name": "orders", "status": "online"}] if args[0] == POD else [],
        )
        .when(r"FROM pod_registry_tables\s+WHERE pod_id", [])
        .when(r"FROM pod_registry_v v ORDER BY", [{"pod_id": POD, "name": "orders", "status": "online"}])
        .when(
            r"FROM pod_registry_tables t JOIN pod_registry_v v",
            [
                {
                    "pod_id": POD,
                    "pod_name": "orders",
                    "schema": "sales",
                    "table": "orders",
                    "status": "online",
                    "endpoint": "http://pod:9000",
                }
            ],
        )
    )


# ---------------------------------------------------------------- status rule (frozen clock)


def test_status_rule_frozen_clock_transitions():
    last = T0
    assert status_for(last, 15, T0) == "online"
    assert status_for(last, 15, T0 + timedelta(seconds=45)) == "online"  # exactly 3x interval is still online
    assert status_for(last, 15, T0 + timedelta(seconds=46)) == "stale"
    assert status_for(last, 15, T0 + timedelta(seconds=300)) == "stale"  # exactly 5 min is not yet offline
    assert status_for(last, 15, T0 + timedelta(seconds=301)) == "offline"


def test_status_never_heartbeated_is_offline():
    assert status_for(None, 15, T0) == "offline"


async def test_register_stores_only_sha256_and_starts_online():
    db = FakeDb()
    svc = PodRegistryService(make_ctx(db=db), now=lambda: T0)
    out = await svc.register(tenant="acme", name="orders", version="1.0", endpoint="http://pod:9000")
    assert len(out["token"]) >= 40
    (sql, args) = db.calls("INSERT INTO pod_registry_pods")[0]
    assert "'online'" in sql
    assert out["token"] not in args
    assert hash_token(out["token"]) in args
    assert T0 in args  # registered_at and last_heartbeat use the injected clock


async def test_register_endpoint_returns_pod_and_token():
    async with app_client(["pod_registry"], db=FakeDb()) as c:
        r = await c.post(f"{PREFIX}/register", json={"tenant": "acme", "name": "orders", "endpoint": "http://x:1"})
        assert r.status_code == 200
        body = r.json()
        assert set(body) == {"pod_id", "token"}
        assert len(body["pod_id"]) == 36 and len(body["token"]) >= 40


async def test_register_validates_body():
    async with app_client(["pod_registry"], db=FakeDb()) as c:
        r = await c.post(f"{PREFIX}/register", json={"tenant": "acme", "name": "x", "heartbeat_interval_s": 0})
        assert r.status_code == 422
        r2 = await c.post(f"{PREFIX}/register", json={"name": "x"})
        assert r2.status_code == 422


async def test_heartbeat_missing_or_wrong_token_is_401():
    async with app_client(["pod_registry"], db=_db()) as c:
        body = {"tables": []}
        assert (await c.post(f"{PREFIX}/{POD}/heartbeat", json=body)).status_code == 401
        bad = {"Authorization": "Bearer nope"}
        assert (await c.post(f"{PREFIX}/{POD}/heartbeat", json=body, headers=bad)).status_code == 401
        basic = {"Authorization": f"Basic {TOKEN}"}
        assert (await c.post(f"{PREFIX}/{POD}/heartbeat", json=body, headers=basic)).status_code == 401


async def test_heartbeat_unknown_pod_or_malformed_id_is_401():
    async with app_client(["pod_registry"], db=_db()) as c:
        auth = {"Authorization": f"Bearer {TOKEN}"}
        r = await c.post(f"{PREFIX}/00000000-0000-4000-8000-000000000000/heartbeat", json={}, headers=auth)
        assert r.status_code == 401
        r2 = await c.post(f"{PREFIX}/not-a-uuid/heartbeat", json={}, headers=auth)
        assert r2.status_code == 401


async def test_heartbeat_with_valid_token_upserts_tables_and_marks_online():
    db = _db()
    async with app_client(["pod_registry"], db=db) as c:
        auth = {"Authorization": f"Bearer {TOKEN}"}
        tables = [
            {
                "schema": "sales",
                "table": "orders",
                "alias": "o",
                "row_filter": "region='eu'",
                "served_snapshot_id": 42,
                "loaded_rows": 100,
                "loaded_at": "2026-12-18T11:59:00Z",
                "policy_version": "3",
            },
            {"schema": "sales", "table": "customers"},
        ]
        r = await c.post(f"{PREFIX}/{POD}/heartbeat", json={"tables": tables, "swap_count": 2}, headers=auth)
        assert r.status_code == 200, r.text
        assert r.json()["tables"] == 2 and r.json()["status"] == "online"
        upserts = db.calls("INSERT INTO pod_registry_tables")
        assert len(upserts) == 2
        assert "ON CONFLICT (pod_id, schema_name, table_name) DO UPDATE" in upserts[0][0]
        assert ("sales", "orders") == (upserts[0][1][1], upserts[0][1][2])
        assert 42 in upserts[0][1] and 100 in upserts[0][1]
        assert db.calls("UPDATE pod_registry_pods SET last_heartbeat")


async def test_heartbeat_rejects_bad_identifiers_and_negative_counts():
    async with app_client(["pod_registry"], db=_db()) as c:
        auth = {"Authorization": f"Bearer {TOKEN}"}
        r = await c.post(
            f"{PREFIX}/{POD}/heartbeat", json={"tables": [{"schema": "Bad-Name", "table": "t"}]}, headers=auth
        )
        assert r.status_code == 422
        r2 = await c.post(f"{PREFIX}/{POD}/heartbeat", json={"tables": [], "swap_count": -1}, headers=auth)
        assert r2.status_code == 422


async def test_list_and_detail_and_unknown_pod():
    async with app_client(["pod_registry"], db=_db()) as c:
        r = await c.get(PREFIX)
        assert r.status_code == 200 and r.json()["total"] == 1 and r.json()["items"][0]["name"] == "orders"
        assert (await c.get(f"{PREFIX}/")).status_code == 200
        r2 = await c.get(f"{PREFIX}/{POD}")
        assert r2.status_code == 200 and r2.json()["tables"] == []
        r3 = await c.get(f"{PREFIX}/00000000-0000-4000-8000-000000000000")
        assert r3.status_code == 404


async def test_delete_is_admin_only():
    async with app_client(["pod_registry"], db=_db(), user="alice") as c:
        assert (await c.delete(f"{PREFIX}/{POD}")).status_code == 403
    async with app_client(["pod_registry"], db=_db(), user="admin") as c:
        assert (await c.delete(f"{PREFIX}/{POD}")).status_code == 404  # FakeDb reports 0 rows deleted
        assert (await c.delete(f"{PREFIX}/not-a-uuid")).status_code == 404


async def test_service_list_tables_shape():
    svc = PodRegistryService(make_ctx(db=_db()))
    rows = await svc.list_tables()
    assert rows[0]["schema"] == "sales" and rows[0]["table"] == "orders"
    assert rows[0]["status"] == "online" and rows[0]["endpoint"] == "http://pod:9000"


async def test_startup_registers_service_with_registry():
    from starkey_api.core.registry import Registry
    from starkey_api.features.pod_registry import startup

    ctx = make_ctx(db=FakeDb(), registry=Registry())
    await startup(ctx)
    assert isinstance(ctx.registry.get("service", "pod_registry"), PodRegistryService)
