"""Health score store + computation (service 'health_score')."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from .compute import DEFAULT_WEIGHTS, normalize_weights, product_score, score_table

RETENTION_DAYS = 90
log = logging.getLogger("console.health_score")


class SettingsError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(UTC)


def _shape(r: dict[str, Any]) -> dict[str, Any]:
    out = dict(r)
    if isinstance(out.get("details"), str):
        out["details"] = json.loads(out["details"])
    out["flags"] = list(out.get("flags") or [])
    return out


class HealthScoreService:
    def __init__(self, ctx: Any, clock: Callable[[], datetime] = _now):
        self.ctx = ctx
        self.clock = clock

    # ---- settings -------------------------------------------------------------------------------
    async def get_weights(self) -> dict[str, float]:
        row = await self.ctx.db.fetchrow("SELECT value FROM health_score_settings WHERE key = 'weights'")
        val = row["value"] if row else None
        if isinstance(val, str):
            val = json.loads(val)
        return normalize_weights(val or DEFAULT_WEIGHTS)

    async def set_weights(self, weights: dict[str, Any]) -> dict[str, float]:
        for k, v in weights.items():
            if k not in DEFAULT_WEIGHTS:
                raise SettingsError(f"unknown weight {k!r}")
            try:
                if float(v) < 0:
                    raise SettingsError(f"weight {k} must be >= 0")
            except (TypeError, ValueError) as e:
                raise SettingsError(f"weight {k} must be a number") from e
        merged = {**await self.get_weights(), **{k: float(v) for k, v in weights.items()}}
        if sum(merged.values()) <= 0:
            raise SettingsError("at least one weight must be positive")
        norm = normalize_weights(merged)
        await self.ctx.db.execute(
            "INSERT INTO health_score_settings (key, value) VALUES ('weights', %s::jsonb) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            json.dumps(norm),
        )
        await self.compute_all()
        return norm

    # ---- computation ----------------------------------------------------------------------------
    async def _inputs(self) -> dict[str, dict[str, Any]]:
        db = self.ctx.db
        rows: dict[str, dict[str, Any]] = {}

        def slot(fqn: str) -> dict[str, Any]:
            return rows.setdefault(
                fqn,
                {"sla_state": None, "checks": 0, "pass_rate": None, "writes": 0, "failed": 0,
                 "incident": False, "queries": 0.0, "upstream_breached": [], "held": False},
            )

        for r in await db.fetch("SELECT fqn, state FROM freshness_sla_status_v WHERE enabled"):
            slot(r["fqn"])["sla_state"] = r["state"]
        for r in await db.fetch("SELECT fqn, checks, pass_rate_30d FROM quality_checks_summary"):
            s = slot(r["fqn"])
            s["checks"] = int(r["checks"] or 0)
            s["pass_rate"] = None if r["pass_rate_30d"] is None else float(r["pass_rate_30d"])
        for r in await db.fetch("SELECT fqn, queries FROM usage_table_30d"):
            slot(r["fqn"])["queries"] = float(r["queries"] or 0)
        for r in await db.fetch("SELECT DISTINCT fqn FROM usage_product_members"):
            slot(r["fqn"])
        writes = await db.fetch(
            "SELECT output_table AS fqn, count(*) AS writes, count(*) FILTER (WHERE state = 'FAILED') AS failed "
            "FROM query_events WHERE NOT internal AND output_table IS NOT NULL "
            "AND end_time > now() - interval '7 days' GROUP BY output_table"
        )
        for r in writes:
            if r["fqn"] in rows:
                rows[r["fqn"]]["writes"] = int(r["writes"])
                rows[r["fqn"]]["failed"] = int(r["failed"])
        for r in await db.fetch("SELECT DISTINCT fqn FROM incidents_open WHERE fqn IS NOT NULL"):
            if r["fqn"] in rows:
                rows[r["fqn"]]["incident"] = True
        await self._upstream_inputs(rows)
        return rows

    async def _upstream_inputs(self, rows: dict[str, dict[str, Any]]) -> None:
        """Best effort: breached direct upstream SLAs (lineage) and DAG nodes held on a running DAG."""
        db = self.ctx.db
        try:
            for r in await db.fetch(
                "SELECT e.dst AS fqn, e.src AS upstream FROM lineage_edges e "
                "JOIN freshness_sla_status_v s ON s.fqn = e.src AND s.enabled AND s.state = 'breached' "
                "WHERE NOT e.stale AND e.src <> e.dst"
            ):
                if r["fqn"] in rows:
                    rows[r["fqn"]]["upstream_breached"].append(r["upstream"])
        except Exception:
            log.warning("upstream breach lookup unavailable", exc_info=True)
        try:
            for r in await db.fetch(
                "SELECT DISTINCT o AS fqn FROM dags_node_runs n JOIN dags_runs d ON d.id = n.dag_run_id, "
                "unnest(n.outputs) o WHERE n.state = 'held' AND d.state = 'running'"
            ):
                if r["fqn"] in rows:
                    rows[r["fqn"]]["held"] = True
        except Exception:
            log.warning("held node lookup unavailable", exc_info=True)

    def _score(self, i: dict[str, Any], weights: dict[str, float]) -> dict[str, Any]:
        return score_table(
            sla_state=i["sla_state"],
            checks=i["checks"],
            pass_rate=i["pass_rate"],
            writes=i["writes"],
            failed=i["failed"],
            open_incident=i["incident"],
            queries_30d=i["queries"],
            weights=weights,
            upstream_breached=sorted(set(i.get("upstream_breached") or [])),
            held=bool(i.get("held")),
        )

    async def compute_all(self, now: datetime | None = None, only: set[str] | None = None) -> int:
        """Snapshot every table that has an SLA, checks, usage or product membership. Returns rows written."""
        now = now or self.clock()
        weights = await self.get_weights()
        inputs = await self._inputs()
        n = 0
        for fqn, i in sorted(inputs.items()):
            if only is not None and fqn not in only:
                continue
            s = self._score(i, weights)
            await self.ctx.db.execute(
                "INSERT INTO health_score_snapshots (fqn, computed_at, score, freshness_score, quality_score, "
                "reliability_score, usage_weight, flags, details) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb) "
                "ON CONFLICT (fqn, computed_at) DO UPDATE SET score = EXCLUDED.score, "
                "freshness_score = EXCLUDED.freshness_score, quality_score = EXCLUDED.quality_score, "
                "reliability_score = EXCLUDED.reliability_score, usage_weight = EXCLUDED.usage_weight, "
                "flags = EXCLUDED.flags, details = EXCLUDED.details",
                fqn, now, s["score"], s["freshness_score"], s["quality_score"], s["reliability_score"],
                s["usage_weight"], s["flags"], json.dumps(s["details"]),
            )
            n += 1
        if only is not None:
            return n
        await self.ctx.db.execute(
            "DELETE FROM health_score_snapshots WHERE computed_at < %s - make_interval(days => %s)", now, RETENTION_DAYS
        )
        return n

    # ---- reads ----------------------------------------------------------------------------------
    async def get(self, fqn: str) -> dict[str, Any] | None:
        r = await self.ctx.db.fetchrow("SELECT * FROM health_score_latest WHERE fqn = %s", fqn.lower())
        return _shape(r) if r else None

    async def history(self, fqn: str, days: int = 30) -> list[dict[str, Any]]:
        rows = await self.ctx.db.fetch(
            "SELECT fqn, computed_at, score, freshness_score, quality_score, reliability_score, flags "
            "FROM health_score_snapshots WHERE fqn = %s AND computed_at > %s - make_interval(days => %s) "
            "ORDER BY computed_at",
            fqn.lower(), self.clock(), days,
        )
        return [_shape(r) for r in rows]

    async def leaderboard(
        self, worst: bool = False, limit: int = 50, q: str | None = None
    ) -> list[dict[str, Any]]:
        order = "ASC" if worst else "DESC"
        needle = (q or "").strip().lower()
        like = "%" + needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = await self.ctx.db.fetch(
            "SELECT * FROM health_score_latest WHERE (%s = '' OR fqn LIKE %s) "  # noqa: S608
            f"ORDER BY score {order}, fqn LIMIT %s",
            needle, like, limit,
        )
        return [_shape(r) for r in rows]

    async def product(self, product_id: int) -> dict[str, Any] | None:
        p = await self.ctx.db.fetchrow("SELECT id, name FROM usage_products WHERE id = %s", product_id)
        if p is None:
            return None
        fqns = [r["fqn"] for r in await self.ctx.db.fetch(
            "SELECT fqn FROM usage_product_members WHERE product_id = %s ORDER BY fqn", product_id)]
        weights = await self.get_weights()
        inputs = await self._inputs() if fqns else {}
        members: list[dict[str, Any]] = []
        for fqn in fqns:
            snap = await self.get(fqn)
            if snap is not None:
                src = snap
            elif fqn in inputs:
                src = self._score(inputs[fqn], weights)
            else:
                continue
            members.append(
                {"fqn": fqn, "score": src["score"], "usage_weight": src["usage_weight"], "flags": src["flags"]}
            )
        agg = product_score(members)
        return {"id": p["id"], "name": p["name"], **agg, "member_scores": members}
