"""PodRegistryService: pod registration, token auth, heartbeats (table state upserts) and status.

Registered as service 'pod_registry' in on_startup. Other features resolve it lazily:
    svc = ctx.registry.get("service", "pod_registry")  # may be None
    tables = await svc.list_tables()                   # [{pod_id, pod_name, endpoint, schema, table, ...}]

Status (also computed by the SQL view starkey.pod_registry_v; both use the same thresholds):
    online  heartbeat age <= 3 x heartbeat_interval_s
    stale   heartbeat age > 3 x heartbeat_interval_s (and <= 5 minutes)
    offline heartbeat age > 5 minutes, or never heartbeated
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from starkey_api.core.context import Ctx

OFFLINE_AFTER_S = 300
STALE_MULTIPLIER = 3

_POD_COLUMNS = (
    "pod_id::text AS pod_id, tenant, name, version, endpoint, owner, heartbeat_interval_s, "
    "registered_at, last_heartbeat, status"
)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def status_for(last_heartbeat: datetime | None, heartbeat_interval_s: int, now: datetime) -> str:
    """Pure status rule (mirrors the SQL view). `now` is injected so tests can freeze the clock."""
    if last_heartbeat is None:
        return "offline"
    age = (now - last_heartbeat).total_seconds()
    if age > OFFLINE_AFTER_S:
        return "offline"
    if age > STALE_MULTIPLIER * heartbeat_interval_s:
        return "stale"
    return "online"


class PodRegistryService:
    def __init__(self, ctx: Ctx, now: Callable[[], datetime] | None = None):
        self.ctx = ctx
        self._now = now or (lambda: datetime.now(UTC))

    def now(self) -> datetime:
        return self._now()

    async def register(
        self,
        *,
        tenant: str,
        name: str,
        version: str | None = None,
        endpoint: str | None = None,
        heartbeat_interval_s: int = 15,
    ) -> dict[str, str]:
        """Create a pod in status online. Returns {pod_id, token}; the token is shown once, only sha256 is stored."""
        pod_id = str(uuid.uuid4())
        token = new_token()
        now = self.now()
        await self.ctx.db.execute(
            "INSERT INTO pod_registry_pods (pod_id, tenant, name, version, endpoint, token_sha256, "
            "heartbeat_interval_s, registered_at, last_heartbeat, status) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'online')",
            pod_id,
            tenant,
            name,
            version,
            endpoint,
            hash_token(token),
            heartbeat_interval_s,
            now,
            now,
        )
        return {"pod_id": pod_id, "token": token}

    async def authenticate(self, pod_id: str, token: str | None) -> dict[str, Any] | None:
        """The pod row when the bearer token matches the pod's stored sha256, else None."""
        if not token:
            return None
        try:
            uuid.UUID(pod_id)
        except (TypeError, ValueError):
            return None
        row = await self.ctx.db.fetchrow(
            "SELECT pod_id::text AS pod_id, token_sha256, heartbeat_interval_s "
            "FROM pod_registry_pods WHERE pod_id = %s",
            pod_id,
        )
        if row is None:
            return None
        if not hmac.compare_digest(hash_token(token), str(row["token_sha256"])):
            return None
        return row

    async def heartbeat(
        self,
        pod_id: str,
        *,
        tables: list[dict[str, Any]],
        swap_count: int = 0,
        error: str | None = None,
    ) -> dict[str, Any]:
        """Upsert the pod's table state and mark it online. Caller must have authenticated the pod already."""
        now = self.now()
        async with self.ctx.db.transaction() as tx:
            for t in tables:
                await tx.execute(
                    "INSERT INTO pod_registry_tables (pod_id, schema_name, table_name, alias, row_filter, "
                    "policy_version, served_snapshot_id, loaded_rows, loaded_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (pod_id, schema_name, table_name) DO UPDATE SET "
                    "alias = EXCLUDED.alias, row_filter = EXCLUDED.row_filter, "
                    "policy_version = EXCLUDED.policy_version, served_snapshot_id = EXCLUDED.served_snapshot_id, "
                    "loaded_rows = EXCLUDED.loaded_rows, loaded_at = EXCLUDED.loaded_at",
                    pod_id,
                    t["schema"],
                    t["table"],
                    t.get("alias"),
                    t.get("row_filter"),
                    t.get("policy_version"),
                    t.get("served_snapshot_id"),
                    t.get("loaded_rows"),
                    t.get("loaded_at"),
                )
            await tx.execute(
                "UPDATE pod_registry_pods SET last_heartbeat = %s, status = 'online' WHERE pod_id = %s",
                now,
                pod_id,
            )
        if error:
            self.ctx.log.warning("pod %s reported error: %s", pod_id, error)
        return {"pod_id": pod_id, "status": "online", "tables": len(tables), "swap_count": swap_count}

    async def list_pods(self) -> list[dict[str, Any]]:
        rows = await self.ctx.db.fetch(
            f"SELECT {_POD_COLUMNS}, "
            "(SELECT count(*) FROM pod_registry_tables t WHERE t.pod_id = v.pod_id) AS table_count "
            "FROM pod_registry_v v ORDER BY name, pod_id",
        )
        return [dict(r) for r in rows]

    async def get_pod(self, pod_id: str) -> dict[str, Any] | None:
        try:
            uuid.UUID(pod_id)
        except (TypeError, ValueError):
            return None
        row = await self.ctx.db.fetchrow(f"SELECT {_POD_COLUMNS} FROM pod_registry_v WHERE pod_id = %s", pod_id)
        if row is None:
            return None
        tables = await self.ctx.db.fetch(
            "SELECT schema_name AS schema, table_name AS table, alias, row_filter, policy_version, "
            "served_snapshot_id, loaded_rows, loaded_at FROM pod_registry_tables "
            "WHERE pod_id = %s ORDER BY schema_name, table_name",
            pod_id,
        )
        out = dict(row)
        out["tables"] = [dict(t) for t in tables]
        return out

    async def delete_pod(self, pod_id: str) -> bool:
        try:
            uuid.UUID(pod_id)
        except (TypeError, ValueError):
            return False
        n = await self.ctx.db.execute("DELETE FROM pod_registry_pods WHERE pod_id = %s", pod_id)
        return bool(n)

    async def list_tables(self) -> list[dict[str, Any]]:
        """One row per (pod, table) for every registered pod, with the pod's computed status."""
        rows = await self.ctx.db.fetch(
            "SELECT v.pod_id::text AS pod_id, v.name AS pod_name, v.tenant, v.endpoint, v.status, "
            "t.schema_name AS schema, t.table_name AS table, t.alias, t.served_snapshot_id, "
            "t.policy_version, t.loaded_rows, t.loaded_at "
            "FROM pod_registry_tables t JOIN pod_registry_v v ON v.pod_id = t.pod_id "
            "ORDER BY v.name, v.pod_id, t.schema_name, t.table_name",
        )
        return [dict(r) for r in rows]
