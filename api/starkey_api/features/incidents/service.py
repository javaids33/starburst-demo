"""Incident store operations (also registered as the 'incidents' service)."""
from __future__ import annotations

import json
from typing import Any

from psycopg.types.json import Jsonb

SEVERITIES = ("info", "warning", "critical")
KINDS = (
    "write_failed", "run_failed", "refresh_failed", "sla_breach", "quality_fail", "cluster_down",
    "schedule_paused", "anomaly", "cost", "workload_impact", "sensitive_exposure",
)


def _row(r: dict[str, Any] | None) -> dict[str, Any] | None:
    if r is None:
        return None
    out = dict(r)
    d = out.get("detail")
    if isinstance(d, str):
        out["detail"] = json.loads(d)
    out.pop("inserted", None)
    return out


class IncidentsService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    async def open(
        self,
        kind: str,
        title: str,
        severity: str = "warning",
        fqn: str | None = None,
        detail: dict[str, Any] | None = None,
        dedup_key: str | None = None,
        source_feature: str | None = None,
    ) -> dict[str, Any]:
        """Upsert on the open dedup key. New row -> bus incident.opened; existing -> count++ and last_seen."""
        if severity not in SEVERITIES:
            raise ValueError(f"bad severity {severity!r}")
        key = dedup_key or f"{kind}:{fqn or ''}"
        row = await self.ctx.db.fetchrow(
            "INSERT INTO incidents_incidents (fqn, kind, severity, title, detail, dedup_key, source_feature) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (dedup_key) WHERE status <> 'resolved' DO UPDATE SET "
            "count = incidents_incidents.count + 1, last_seen_at = now(), detail = EXCLUDED.detail, "
            "title = EXCLUDED.title "
            "RETURNING *, (xmax = 0) AS inserted",
            fqn, kind, severity, title, Jsonb(detail or {}), key, source_feature,
        )
        assert row is not None
        inserted = bool(row.get("inserted"))
        out = _row(row) or {}
        if inserted:
            self.ctx.bus.publish("incident.opened", out)
        return out

    async def resolve(
        self, dedup_key: str | None = None, id: int | None = None, resolution: str = "", prefix: bool = False
    ) -> list[dict[str, Any]]:
        if dedup_key is None and id is None:
            raise ValueError("dedup_key or id required")
        if id is not None:
            where, arg = "id = %s", id
        elif prefix:
            where, arg = "starts_with(dedup_key, %s)", dedup_key
        else:
            where, arg = "dedup_key = %s", dedup_key
        rows = await self.ctx.db.fetch(
            "UPDATE incidents_incidents SET status = 'resolved', resolved_at = now(), resolution = %s "
            f"WHERE {where} AND status <> 'resolved' RETURNING *",
            resolution, arg,
        )
        out = [_row(r) or {} for r in rows]
        for r in out:
            self.ctx.bus.publish("incident.resolved", r)
        return out

    async def ack(self, id: int, user: str) -> dict[str, Any] | None:
        row = await self.ctx.db.fetchrow(
            "UPDATE incidents_incidents SET status = 'ack', acked_by = %s "
            "WHERE id = %s AND status = 'open' RETURNING *",
            user, id,
        )
        if row is None:
            row = await self.ctx.db.fetchrow(
                "SELECT * FROM incidents_incidents WHERE id = %s AND status = 'ack'", id
            )
        return _row(row)

    async def rule(self, kind: str) -> dict[str, Any]:
        r = await self.ctx.db.fetchrow("SELECT kind, enabled, params FROM incidents_rules WHERE kind = %s", kind)
        if r is None:
            return {"kind": kind, "enabled": True, "params": {}}
        p = r.get("params")
        if isinstance(p, str):
            p = json.loads(p)
        return {"kind": kind, "enabled": bool(r["enabled"]), "params": p or {}}
