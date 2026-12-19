"""Freshness SLA store + evaluator (service 'freshness_sla')."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from datetime import UTC, datetime, time
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .evaluate import evaluate

KINDS = ("daily_by", "max_age")
FIELDS = ("fqn", "kind", "deadline_time", "tz", "max_age_minutes", "grace_minutes", "owner", "enabled")


class SlaError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(UTC)


def normalize(data: dict[str, Any], partial: bool = False) -> dict[str, Any]:
    """Validate/normalise an SLA payload. With partial=True only supplied keys are checked."""
    out = {k: data[k] for k in FIELDS if k in data}
    if "fqn" in out:
        out["fqn"] = str(out["fqn"]).strip().lower()
        if len(out["fqn"].split(".")) != 3 or not all(out["fqn"].split(".")):
            raise SlaError("fqn must be catalog.schema.table")
    if "kind" in out and out["kind"] not in KINDS:
        raise SlaError(f"kind must be one of {KINDS}")
    if isinstance(out.get("deadline_time"), str):
        try:
            out["deadline_time"] = time.fromisoformat(out["deadline_time"])
        except ValueError as e:
            raise SlaError("deadline_time must be HH:MM[:SS]") from e
    if "tz" in out:
        try:
            ZoneInfo(out["tz"])
        except (ZoneInfoNotFoundError, ValueError, KeyError) as e:
            raise SlaError(f"unknown timezone {out['tz']!r}") from e
    if not partial:
        out.setdefault("tz", "UTC")
        out.setdefault("grace_minutes", 0)
        out.setdefault("enabled", True)
        if "fqn" not in out or "kind" not in out:
            raise SlaError("fqn and kind are required")
    kind = out.get("kind")
    if kind == "daily_by" and not partial and out.get("deadline_time") is None:
        raise SlaError("daily_by requires deadline_time")
    if kind == "max_age" and not partial and not out.get("max_age_minutes"):
        raise SlaError("max_age requires max_age_minutes")
    if out.get("max_age_minutes") is not None and int(out["max_age_minutes"]) <= 0:
        raise SlaError("max_age_minutes must be positive")
    if out.get("grace_minutes") is not None and int(out["grace_minutes"]) < 0:
        raise SlaError("grace_minutes must be >= 0")
    return out


def shape_sla(r: dict[str, Any]) -> dict[str, Any]:
    out = dict(r)
    dl = out.get("deadline_time")
    if isinstance(dl, time):
        out["deadline_time"] = dl.strftime("%H:%M:%S")
    return out


class FreshnessSlaService:
    def __init__(self, ctx: Any, clock: Callable[[], datetime] = _now):
        self.ctx = ctx
        self.clock = clock

    # ---- CRUD ----------------------------------------------------------------------------------
    async def list_slas(self) -> list[dict[str, Any]]:
        rows = await self.ctx.db.fetch("SELECT * FROM freshness_sla_slas ORDER BY fqn")
        return [shape_sla(r) for r in rows]

    async def get_sla(self, sla_id: int) -> dict[str, Any] | None:
        r = await self.ctx.db.fetchrow("SELECT * FROM freshness_sla_slas WHERE id = %s", sla_id)
        return shape_sla(r) if r else None

    async def get_sla_by_fqn(self, fqn: str) -> dict[str, Any] | None:
        r = await self.ctx.db.fetchrow("SELECT * FROM freshness_sla_slas WHERE fqn = %s", fqn)
        return shape_sla(r) if r else None

    async def create_sla(self, data: dict[str, Any]) -> dict[str, Any]:
        d = normalize(data)
        cols = list(d)
        row = await self.ctx.db.fetchrow(
            f"INSERT INTO freshness_sla_slas ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING *",
            *[d[c] for c in cols],
        )
        assert row is not None
        return shape_sla(row)

    async def update_sla(self, sla_id: int, data: dict[str, Any]) -> dict[str, Any] | None:
        d = normalize(data, partial=True)
        cur = await self.get_sla(sla_id)
        if cur is None:
            return None
        if d:
            merged = normalize({**cur, **d})
            d = {k: merged[k] for k in d}
            sets = ", ".join(f"{k} = %s" for k in d)
            await self.ctx.db.execute(
                f"UPDATE freshness_sla_slas SET {sets} WHERE id = %s", *d.values(), sla_id
            )
        return await self.get_sla(sla_id)

    async def delete_sla(self, sla_id: int) -> bool:
        sla = await self.get_sla(sla_id)
        if sla is None:
            return False
        await self._recover(sla, "SLA deleted")
        await self.ctx.db.execute("DELETE FROM freshness_sla_status WHERE fqn = %s", sla["fqn"])
        await self.ctx.db.execute("DELETE FROM freshness_sla_slas WHERE id = %s", sla_id)
        return True

    async def status(self) -> list[dict[str, Any]]:
        rows = await self.ctx.db.fetch("SELECT * FROM freshness_sla_status_v ORDER BY fqn")
        return [shape_sla(r) for r in rows]

    async def breaches(self, fqn: str | None = None, open_only: bool = False) -> list[dict[str, Any]]:
        where, args = [], []
        if fqn:
            where.append("fqn = %s")
            args.append(fqn)
        if open_only:
            where.append("resolved_at IS NULL")
        sql = "SELECT * FROM freshness_sla_breaches"
        if where:
            sql += " WHERE " + " AND ".join(where)
        return await self.ctx.db.fetch(sql + " ORDER BY detected_at DESC, id DESC LIMIT 500", *args)

    # ---- evaluation ----------------------------------------------------------------------------
    async def _last_updated(self, fqn: str) -> datetime | None:
        fresh = self.ctx.registry.service("freshness")
        if fresh is None:
            return None
        rec = fresh.get(fqn)
        if inspect.isawaitable(rec):
            rec = await rec
        return (rec or {}).get("last_data_change_at")

    async def _recover(self, sla: dict[str, Any], resolution: str) -> bool:
        rows = await self.ctx.db.fetch(
            "UPDATE freshness_sla_breaches SET resolved_at = now() WHERE sla_id = %s AND resolved_at IS NULL "
            "RETURNING id",
            sla["id"],
        )
        if not rows:
            return False
        inc = self.ctx.registry.service("incidents")
        if inc is not None:
            await inc.resolve(dedup_key=f"sla:{sla['fqn']}", resolution=resolution)
        return True

    async def evaluate_sla(self, sla: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
        now = now or self.clock()
        fqn = sla["fqn"]
        if not sla.get("enabled", True):
            await self._recover(sla, "SLA disabled")
            return {"fqn": fqn, "state": "unknown", "enabled": False}
        last = await self._last_updated(fqn)
        state, due = evaluate(sla, last, now)
        prev = await self.ctx.db.fetchrow("SELECT breached_since FROM freshness_sla_status WHERE fqn = %s", fqn)
        since = (prev or {}).get("breached_since")
        if state == "breached":
            since = since or now
            opened = await self.ctx.db.fetchrow(
                "INSERT INTO freshness_sla_breaches (sla_id, fqn, due_at, detected_at) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (sla_id) WHERE resolved_at IS NULL DO NOTHING RETURNING id",
                sla["id"], fqn, due, now,
            )
            if opened is not None:
                inc = self.ctx.registry.service("incidents")
                if inc is not None:
                    await inc.open(
                        kind="sla_breach",
                        title=f"Freshness SLA breached: {fqn}",
                        severity="critical",
                        fqn=fqn,
                        detail={"sla_id": sla["id"], "sla_kind": sla["kind"],
                                "due_at": due.isoformat() if due else None,
                                "last_updated_at": last.isoformat() if last else None,
                                "owner": sla.get("owner")},
                        dedup_key=f"sla:{fqn}",
                        source_feature="freshness_sla",
                    )
        else:
            since = None
            await self._recover(sla, "data refreshed within SLA")
        await self.ctx.db.execute(
            "INSERT INTO freshness_sla_status (fqn, last_updated_at, state, due_at, evaluated_at, breached_since) "
            "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (fqn) DO UPDATE SET "
            "last_updated_at = EXCLUDED.last_updated_at, state = EXCLUDED.state, due_at = EXCLUDED.due_at, "
            "evaluated_at = EXCLUDED.evaluated_at, breached_since = EXCLUDED.breached_since",
            fqn, last, state, due, now, since,
        )
        return {"fqn": fqn, "state": state, "due_at": due, "last_updated_at": last, "breached_since": since}

    async def evaluate_all(self, now: datetime | None = None) -> list[dict[str, Any]]:
        out = []
        for sla in await self.list_slas():
            try:
                out.append(await self.evaluate_sla(sla, now))
            except Exception:
                self.ctx.log.exception("freshness_sla: evaluating %s failed", sla["fqn"])
        return out
