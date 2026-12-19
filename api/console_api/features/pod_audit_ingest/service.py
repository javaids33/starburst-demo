"""PodAuditService: batch ingest, per-pod usage summary and 30-day retention.

Records come from dlsidecar's audit buffer (POST /batch with the pod's Bearer token). The pod is identified by
the token: sha256(token) must equal pod_registry_pods.token_sha256 (the pod_registry producer contract).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlglot
from pydantic import BaseModel, Field
from sqlglot import expressions as exp

from console_api.core.context import Ctx
from console_api.core.sqlsafe import fqn

RETENTION_DAYS = 30
PURGE_BATCH = 5000
PURGE_INTERVAL_S = 3600
MAX_BATCH_BYTES = 5 * 1024 * 1024
MAX_EVENTS_PER_BATCH = 10000
TOP_TABLES = 10
SUMMARY_SQL_SAMPLE = 5000


class AuditEventIn(BaseModel):
    ts: datetime
    sql_hash: str = Field(min_length=1, max_length=128)
    sql_text: str | None = Field(default=None, max_length=1_000_000)
    engine: str | None = Field(default=None, max_length=64)
    duration_ms: float | None = Field(default=None, ge=0)
    rows: int | None = Field(default=None, ge=0)
    snapshot_id: int | None = Field(default=None, ge=0)
    user_name: str | None = Field(default=None, max_length=256)
    error: str | None = Field(default=None, max_length=2000)


class BatchIn(BaseModel):
    events: list[AuditEventIn] = Field(default_factory=list, max_length=MAX_EVENTS_PER_BATCH)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def extract_tables(sql: str) -> list[str]:
    """Table names referenced by a SQL text (sqlglot, Trino dialect). Unparseable SQL yields no tables.

    Three-part names become canonical fqn(); CTE references are not tables.
    """
    try:
        trees = sqlglot.parse(sql, read="trino")
    except Exception:  # noqa: BLE001 - any parser failure just means "no tables"
        return []
    names: list[str] = []
    for tree in trees:
        if tree is None:
            continue
        ctes = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
        for t in tree.find_all(exp.Table):
            if not t.name:
                continue
            if not t.db and t.name.lower() in ctes:
                continue
            parts = [p for p in (t.catalog, t.db, t.name) if p]
            if len(parts) == 3:
                names.append(fqn(parts[0], parts[1], parts[2]))
            else:
                names.append(".".join(p.lower() for p in parts))
    return names


def _iso_or_none(v: Any) -> Any:
    return v.isoformat() if isinstance(v, datetime) else v


class PodAuditService:
    def __init__(self, ctx: Ctx, now: Callable[[], datetime] | None = None):
        self.ctx = ctx
        self._now = now or (lambda: datetime.now(UTC))

    async def pod_for_token(self, token: str | None) -> str | None:
        """pod_id whose stored sha256 matches the bearer token, else None."""
        if not token:
            return None
        digest = hash_token(token)
        row = await self.ctx.db.fetchrow(
            "SELECT pod_id::text AS pod_id, token_sha256 FROM pod_registry_pods WHERE token_sha256 = %s",
            digest,
        )
        if row is None or not hmac.compare_digest(digest, str(row["token_sha256"])):
            return None
        return str(row["pod_id"])

    async def pod_exists(self, pod_id: str) -> bool:
        row = await self.ctx.db.fetchrow("SELECT 1 AS ok FROM pod_registry_pods WHERE pod_id = %s", pod_id)
        return row is not None

    async def ingest(self, pod_id: str, events: list[AuditEventIn]) -> int:
        if not events:
            return 0
        rows = [
            (
                pod_id,
                e.ts,
                e.sql_hash,
                e.sql_text,
                e.engine,
                e.duration_ms,
                e.rows,
                e.snapshot_id,
                e.user_name,
                e.error,
            )
            for e in events
        ]
        await self.ctx.db.executemany(
            "INSERT INTO pod_audit_ingest_events (pod_id, ts, sql_hash, sql_text, engine, duration_ms, "
            '"rows", snapshot_id, user_name, error) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)',
            rows,
        )
        return len(rows)

    async def summary(self, pod_id: str, window_s: int) -> dict[str, Any]:
        since = self._now() - timedelta(seconds=window_s)
        totals = (
            await self.ctx.db.fetchrow(
                "SELECT count(*) AS total, "
                "percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) AS p50_ms, "
                "percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms, "
                "count(*) FILTER (WHERE error IS NOT NULL) AS errors "
                "FROM pod_audit_ingest_events WHERE pod_id = %s AND ts >= %s",
                pod_id,
                since,
            )
            or {}
        )
        total = int(totals.get("total") or 0)
        errors = int(totals.get("errors") or 0)
        engines = await self.ctx.db.fetch(
            "SELECT coalesce(engine, 'unknown') AS engine, count(*) AS count "
            "FROM pod_audit_ingest_events WHERE pod_id = %s AND ts >= %s "
            "GROUP BY 1 ORDER BY count DESC, engine",
            pod_id,
            since,
        )
        sampled = await self.ctx.db.fetch(
            "SELECT sql_text FROM pod_audit_ingest_events "
            "WHERE pod_id = %s AND ts >= %s AND sql_text IS NOT NULL ORDER BY ts DESC LIMIT %s",
            pod_id,
            since,
            SUMMARY_SQL_SAMPLE,
        )
        counts: dict[str, int] = {}
        for row in sampled:
            for name in extract_tables(str(row["sql_text"])):
                counts[name] = counts.get(name, 0) + 1
        top_tables = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_TABLES]
        return {
            "pod_id": pod_id,
            "window_s": window_s,
            "total": total,
            "qps": round(total / window_s, 4) if window_s else 0.0,
            "p50_ms": _round(totals.get("p50_ms")),
            "p95_ms": _round(totals.get("p95_ms")),
            "errors": errors,
            "error_rate": round(errors / total, 4) if total else 0.0,
            "engines": [{"engine": r["engine"], "count": int(r["count"])} for r in engines],
            "top_tables": [{"table": name, "count": count} for name, count in top_tables],
            "sql_text_events": len(sampled),
            "since": _iso_or_none(since),
        }

    async def purge_old(self, now: datetime | None = None) -> int:
        """Delete records older than RETENTION_DAYS, in batches. Returns the number deleted."""
        cutoff = (now or self._now()) - timedelta(days=RETENTION_DAYS)
        deleted = 0
        while True:
            n = await self.ctx.db.execute(
                "DELETE FROM pod_audit_ingest_events WHERE id IN "
                "(SELECT id FROM pod_audit_ingest_events WHERE ts < %s LIMIT %s)",
                cutoff,
                PURGE_BATCH,
            )
            deleted += n
            if n < PURGE_BATCH:
                return deleted


def _round(v: Any) -> float | None:
    return None if v is None else round(float(v), 3)


async def retention_worker(ctx: Ctx) -> None:
    """Hourly: drop records older than 30 days. Errors are logged and retried on the next tick."""
    svc = PodAuditService(ctx)
    while True:
        try:
            deleted = await svc.purge_old()
            if deleted:
                ctx.log.info("pod_audit_ingest retention deleted %d rows", deleted)
        except Exception as exc:  # noqa: BLE001 - a failed purge must not stop the worker
            ctx.log.warning("pod_audit_ingest retention failed: %s", exc)
        await asyncio.sleep(PURGE_INTERVAL_S)
