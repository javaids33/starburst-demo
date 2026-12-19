"""Real-Postgres tests (throwaway schema via pg_db; skipped unless STARKEY_TEST_DATABASE_URL is set).

Covers register -> online, token auth, heartbeat upserts, the SQL status view under backdated heartbeats,
and delete cascade. The view uses now(); heartbeats use the real clock and are backdated with SQL.
"""

import pytest

from starkey_api.features.pod_registry.service import PodRegistryService
from starkey_api.testing.db import make_ctx

pytestmark = pytest.mark.pg_features("pod_registry")


async def _pod(db):
    # real clock: the status view compares against now(), so register/heartbeat must use the same clock
    svc = PodRegistryService(make_ctx(db=db))
    reg = await svc.register(tenant="acme", name="orders", version="1.0", endpoint="http://pod:9000")
    return svc, reg


async def test_register_is_online_and_token_is_hashed(pg_db):
    svc, reg = await _pod(pg_db)
    pod = await svc.get_pod(reg["pod_id"])
    assert pod["status"] == "online"
    stored = await pg_db.fetchval("SELECT token_sha256 FROM pod_registry_pods WHERE pod_id = %s", reg["pod_id"])
    assert stored != reg["token"] and len(stored) == 64
    assert await svc.authenticate(reg["pod_id"], reg["token"]) is not None
    assert await svc.authenticate(reg["pod_id"], "wrong") is None
    assert await svc.authenticate(reg["pod_id"], None) is None


async def test_heartbeat_upserts_tables_without_duplicates(pg_db):
    svc, reg = await _pod(pg_db)
    t = {"schema": "sales", "table": "orders", "alias": "o", "served_snapshot_id": 1, "loaded_rows": 10}
    await svc.heartbeat(reg["pod_id"], tables=[t])
    await svc.heartbeat(
        reg["pod_id"],
        tables=[{**t, "served_snapshot_id": 2, "loaded_rows": 20, "row_filter": "region = 'eu'"}],
    )
    pod = await svc.get_pod(reg["pod_id"])
    assert len(pod["tables"]) == 1
    assert pod["tables"][0]["served_snapshot_id"] == 2 and pod["tables"][0]["loaded_rows"] == 20
    rows = await svc.list_tables()
    assert len(rows) == 1 and rows[0]["table"] == "orders" and rows[0]["status"] == "online"


async def test_status_view_transitions_with_backdated_heartbeat(pg_db):
    svc, reg = await _pod(pg_db)
    pid = reg["pod_id"]
    # interval 15s: stale after 45s, offline after 300s
    await pg_db.execute(
        "UPDATE pod_registry_pods SET last_heartbeat = now() - interval '100 seconds' WHERE pod_id = %s", pid
    )
    assert (await svc.get_pod(pid))["status"] == "stale"
    await pg_db.execute(
        "UPDATE pod_registry_pods SET last_heartbeat = now() - interval '10 minutes' WHERE pod_id = %s", pid
    )
    assert (await svc.get_pod(pid))["status"] == "offline"
    # a heartbeat brings it back online
    await svc.heartbeat(pid, tables=[])
    assert (await svc.get_pod(pid))["status"] == "online"


async def test_view_hides_token_hash_and_delete_cascades(pg_db):
    svc, reg = await _pod(pg_db)
    await svc.heartbeat(reg["pod_id"], tables=[{"schema": "s", "table": "t"}])
    assert "token_sha256" not in (await svc.get_pod(reg["pod_id"]))
    assert await svc.delete_pod(reg["pod_id"]) is True
    assert await svc.get_pod(reg["pod_id"]) is None
    left = await pg_db.fetchval("SELECT count(*) FROM pod_registry_tables")
    assert left == 0
    assert await svc.delete_pod(reg["pod_id"]) is False
