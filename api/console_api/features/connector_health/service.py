"""connector_health service: per-catalog probes, per-minute error rollup from query_events, error-rate reads.

Definitions (see docs/features/connector_health.md):
- probe: `SELECT 1 FROM <cat>.information_schema.schemata LIMIT 1` as source `console-internal`, 10s timeout.
- rollup: watermark consumer `connector_health` over query_events_completed (internal rows excluded by the
  watermark). A query counts toward every catalog it touched (`catalogs`, falling back to the session `catalog`).
  Only state FAILED counts as a failure. error_type USER_ERROR is a user failure; anything else
  (EXTERNAL, INTERNAL_ERROR, INSUFFICIENT_RESOURCES, untyped) is an external failure.
- p95_wall_s is recomputed from query_events for every touched minute bucket, so it stays exact.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from console_api.core import watermark
from console_api.core.context import Ctx
from console_api.core.tags import console_tags

CONSUMER = "connector_health"
BATCH = 500
RETENTION_DAYS = 7
PROBE_TIMEOUT_S = 10.0
PROBE_SOURCE = "console-internal"
PROBE_CONCURRENCY = 8
SKIP_CATALOGS = frozenset({"system", "jmx"})
DEFAULT_WINDOW_MIN = 60
MAX_WINDOW_MIN = 1440
CATALOG_RE = re.compile(r"^[a-z0-9_][a-z0-9_\-]{0,127}$")

log = logging.getLogger("console.connector_health")

# Catalog set of a query_events row: `catalogs`, else the session `catalog`.
CATALOGS_EXPR = (
    "CASE WHEN cardinality(e.catalogs) > 0 THEN e.catalogs "
    "WHEN e.catalog IS NULL THEN '{}'::text[] ELSE ARRAY[e.catalog] END"
)

_UPSERT_STATS = (
    "INSERT INTO connector_health_stats (catalog, bucket_start, queries, failures_external, failures_user) "
    "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (catalog, bucket_start) DO UPDATE SET "
    "queries = connector_health_stats.queries + EXCLUDED.queries, "
    "failures_external = connector_health_stats.failures_external + EXCLUDED.failures_external, "
    "failures_user = connector_health_stats.failures_user + EXCLUDED.failures_user"
)
# Exact p95 for one (catalog, minute) bucket, recomputed from query_events after each fold.
_P95_BUCKET = (
    "UPDATE connector_health_stats AS s SET p95_wall_s = (SELECT "
    "percentile_cont(0.95) WITHIN GROUP (ORDER BY e.wall_s) FROM query_events_completed e "
    "WHERE NOT e.internal AND e.end_time >= %s::timestamptz "
    "AND e.end_time < %s::timestamptz + interval '1 minute' AND %s = ANY(" + CATALOGS_EXPR + ")) "
    "WHERE s.catalog = %s AND s.bucket_start = %s"
)
_P95_WINDOW = (
    "SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY e.wall_s) AS p95 FROM query_events_completed e "
    "WHERE NOT e.internal AND e.end_time >= %s AND e.end_time < %s AND %s = ANY(" + CATALOGS_EXPR + ")"
)


# ---------------------------------------------------------------- pure helpers


@dataclass
class Counts:
    queries: int = 0
    failures_external: int = 0
    failures_user: int = 0


def normalize_catalog(name: str) -> str:
    """Lowercase, trimmed catalog name; ValueError when it cannot be a Trino catalog."""
    n = (name or "").strip().lower()
    if not CATALOG_RE.match(n):
        raise ValueError(f"invalid catalog name: {name!r}")
    return n


def qident(name: str) -> str:
    """Double-quoted identifier (escapes embedded quotes; catalog names are validated upstream)."""
    return '"' + name.replace('"', '""') + '"'


def catalogs_of(row: dict[str, Any]) -> list[str]:
    raw = list(row.get("catalogs") or []) or ([row["catalog"]] if row.get("catalog") else [])
    out = {str(c).strip().lower() for c in raw if c}
    return sorted(c for c in out if c not in SKIP_CATALOGS)


def failure_kind(row: dict[str, Any]) -> str | None:
    """None when the query did not fail; 'user' for USER_ERROR; 'external' for every other failure."""
    if str(row.get("state") or "").upper() != "FAILED":
        return None
    return "user" if str(row.get("error_type") or "").upper() == "USER_ERROR" else "external"


def minute_of(row: dict[str, Any], now: datetime | None = None) -> datetime:
    ts = row.get("end_time") or row.get("received_at") or now or datetime.now(UTC)
    return ts.replace(second=0, microsecond=0)


def summarize(rows: list[dict[str, Any]]) -> dict[tuple[str, datetime], Counts]:
    """Fold completed query_events rows into {(catalog, minute): Counts}. Pure; no DB access."""
    out: dict[tuple[str, datetime], Counts] = {}
    for r in rows:
        minute = minute_of(r)
        kind = failure_kind(r)
        for cat in catalogs_of(r):
            c = out.setdefault((cat, minute), Counts())
            c.queries += 1
            if kind == "external":
                c.failures_external += 1
            elif kind == "user":
                c.failures_user += 1
    return out


def error_rate(queries: int, external_failures: int) -> float:
    return (external_failures / queries) if queries else 0.0


# ---------------------------------------------------------------- rollup


async def fold(tx: Any, rows: list[dict[str, Any]]) -> int:
    """Fold a watermark batch into the per-minute stats. Rows already in connector_health_processed are skipped."""
    fresh: list[dict[str, Any]] = []
    for r in rows:
        n = await tx.execute(
            "INSERT INTO connector_health_processed (query_id) VALUES (%s) ON CONFLICT (query_id) DO NOTHING",
            r["query_id"],
        )
        if n:
            fresh.append(r)
    sums = summarize(fresh)
    for (cat, minute), c in sums.items():
        await tx.execute(_UPSERT_STATS, cat, minute, c.queries, c.failures_external, c.failures_user)
    for cat, minute in sums:
        await tx.execute(_P95_BUCKET, minute, minute, cat, cat, minute)
    return len(fresh)


async def rollup_once(ctx: Ctx, limit: int = BATCH) -> int:
    """Process one watermark batch. Returns the number of query_events rows read."""
    async with watermark.batch(ctx, CONSUMER, limit=limit) as rows:
        if rows:
            async with ctx.db.transaction() as tx:
                await fold(tx, rows)
    return len(rows)


# ---------------------------------------------------------------- probes


async def probe_catalog(ctx: Ctx, catalog: str) -> dict[str, Any]:
    """Run the probe, store a row in connector_health_probes and return it. Never raises for Trino failures."""
    ts = datetime.now(UTC)
    ok = False
    latency: int | None = None
    error: str | None = None
    if ctx.trino is None:
        error = "trino client unavailable"
    else:
        sql = f"SELECT 1 FROM {qident(catalog)}.information_schema.schemata LIMIT 1"
        t0 = time.monotonic()
        try:
            res = await asyncio.wait_for(
                ctx.trino.execute(
                    sql,
                    source=PROBE_SOURCE,
                    client_tags=console_tags("connector_health", kind="probe"),
                    timeout_s=PROBE_TIMEOUT_S,
                ),
                PROBE_TIMEOUT_S + 2,
            )
            latency = int((time.monotonic() - t0) * 1000)
            if res.error is None:
                ok = True
            else:
                error = res.error.message
        except Exception as e:  # trino unreachable, timeout, bad response
            latency = int((time.monotonic() - t0) * 1000)
            error = str(e) or type(e).__name__
    if error is not None:
        error = error[:500]
    await ctx.db.execute(
        "INSERT INTO connector_health_probes (catalog, ts, ok, latency_ms, error) VALUES (%s, %s, %s, %s, %s)",
        catalog,
        ts,
        ok,
        latency,
        error,
    )
    return {"catalog": catalog, "ts": ts.isoformat(), "ok": ok, "latency_ms": latency, "error": error}


async def opted_out(db: Any) -> set[str]:
    rows = await db.fetch("SELECT catalog FROM connector_health_optout")
    return {str(r["catalog"]) for r in rows}


async def probe_targets(ctx: Ctx) -> list[str]:
    """Catalogs to probe automatically: SHOW CATALOGS minus system, jmx and opted-out catalogs."""
    if ctx.trino is None:
        return []
    res = await ctx.trino.execute(
        "SHOW CATALOGS",
        source=PROBE_SOURCE,
        client_tags=console_tags("connector_health", kind="discover"),
        timeout_s=PROBE_TIMEOUT_S,
    )
    if res.error is not None:
        raise RuntimeError(f"SHOW CATALOGS failed: {res.error.message}")
    names = {str(r[0]).strip().lower() for r in res.rows if r and r[0]}
    skip = SKIP_CATALOGS | await opted_out(ctx.db)
    return sorted(n for n in names if n not in skip)


async def probe_all(ctx: Ctx) -> list[dict[str, Any]]:
    targets = await probe_targets(ctx)
    sem = asyncio.Semaphore(PROBE_CONCURRENCY)

    async def one(cat: str) -> dict[str, Any]:
        async with sem:
            return await probe_catalog(ctx, cat)

    return list(await asyncio.gather(*(one(c) for c in targets)))


async def prune(db: Any, days: int = RETENTION_DAYS) -> None:
    await db.execute("DELETE FROM connector_health_probes WHERE ts < now() - make_interval(days => %s)", days)
    await db.execute("DELETE FROM connector_health_stats WHERE bucket_start < now() - make_interval(days => %s)", days)
    await db.execute(
        "DELETE FROM connector_health_pushdown WHERE explained_at < now() - make_interval(days => %s)", days
    )
    await db.execute(
        "DELETE FROM connector_health_processed WHERE processed_at < now() - make_interval(days => %s)", days
    )


# ---------------------------------------------------------------- reads


async def set_optout(db: Any, catalog: str, opted: bool, actor: str) -> None:
    if opted:
        await db.execute(
            "INSERT INTO connector_health_optout (catalog, opted_out_at, actor) VALUES (%s, now(), %s) "
            "ON CONFLICT (catalog) DO UPDATE SET opted_out_at = now(), actor = EXCLUDED.actor",
            catalog,
            actor,
        )
    else:
        await db.execute("DELETE FROM connector_health_optout WHERE catalog = %s", catalog)


async def window_p95(db: Any, catalog: str, since: datetime, until: datetime) -> float | None:
    v = await db.fetchval(_P95_WINDOW, since, until, catalog)
    return float(v) if v is not None else None


async def error_rate_window(db: Any, catalog: str, since: datetime, until: datetime) -> dict[str, Any]:
    since_m = since.replace(second=0, microsecond=0)
    row = await db.fetchrow(
        "SELECT COALESCE(SUM(queries), 0) AS queries, COALESCE(SUM(failures_external), 0) AS external_failures, "
        "COALESCE(SUM(failures_user), 0) AS user_failures FROM connector_health_stats "
        "WHERE catalog = %s AND bucket_start >= %s AND bucket_start < %s",
        catalog,
        since_m,
        until,
    )
    row = row or {}
    queries = int(row.get("queries") or 0)
    ext = int(row.get("external_failures") or 0)
    return {
        "catalog": catalog,
        "since": since.isoformat(),
        "until": until.isoformat(),
        "queries": queries,
        "external_failures": ext,
        "user_failures": int(row.get("user_failures") or 0),
        "rate": error_rate(queries, ext),
        "p95_wall_s": await window_p95(db, catalog, since, until),
    }


async def latest_probes(db: Any) -> dict[str, dict[str, Any]]:
    rows = await db.fetch(
        "SELECT DISTINCT ON (catalog) catalog, ts, ok, latency_ms, error FROM connector_health_probes "
        "WHERE ts >= now() - interval '7 days' ORDER BY catalog, ts DESC"
    )
    return {
        str(r["catalog"]): {
            "ts": r["ts"].isoformat() if r.get("ts") else None,
            "ok": bool(r["ok"]),
            "latency_ms": r.get("latency_ms"),
            "error": r.get("error"),
        }
        for r in rows
    }


async def catalog_overview(db: Any, minutes: int = DEFAULT_WINDOW_MIN) -> dict[str, Any]:
    """{items, total}: one card per catalog seen in probes, rollups or opt-outs in the retention window."""
    now = datetime.now(UTC)
    since = now - timedelta(minutes=minutes)
    names_rows = await db.fetch(
        "SELECT catalog FROM connector_health_probes WHERE ts >= now() - interval '7 days' "
        "UNION SELECT catalog FROM connector_health_stats WHERE bucket_start >= now() - interval '7 days' "
        "UNION SELECT catalog FROM connector_health_optout"
    )
    names = sorted({str(r["catalog"]) for r in names_rows if r.get("catalog") and r["catalog"] not in SKIP_CATALOGS})
    probes = await latest_probes(db)
    stats = {
        str(r["catalog"]): r
        for r in await db.fetch(
            "SELECT catalog, SUM(queries) AS queries, SUM(failures_external) AS external_failures, "
            "SUM(failures_user) AS user_failures FROM connector_health_stats WHERE bucket_start >= %s GROUP BY catalog",
            since.replace(second=0, microsecond=0),
        )
    }
    p95s = {
        str(r["catalog"]): float(r["p95"]) if r.get("p95") is not None else None
        for r in await db.fetch(
            "SELECT c.cat AS catalog, percentile_cont(0.95) WITHIN GROUP (ORDER BY e.wall_s) AS p95 "
            "FROM query_events_completed e CROSS JOIN LATERAL unnest(" + CATALOGS_EXPR + ") AS c(cat) "
            "WHERE NOT e.internal AND e.end_time >= %s GROUP BY c.cat",
            since,
        )
    }
    optouts = await opted_out(db)
    items = []
    for name in names:
        s = stats.get(name) or {}
        queries = int(s.get("queries") or 0)
        ext = int(s.get("external_failures") or 0)
        items.append(
            {
                "catalog": name,
                "opted_out": name in optouts,
                "probe": probes.get(name),
                "window": {
                    "minutes": minutes,
                    "queries": queries,
                    "failures_external": ext,
                    "failures_user": int(s.get("user_failures") or 0),
                    "rate": error_rate(queries, ext),
                    "p95_wall_s": p95s.get(name),
                },
            }
        )
    return {"items": items, "total": len(items)}


async def series(db: Any, catalog: str, minutes: int) -> dict[str, Any]:
    """Per-minute series for the last `minutes` minutes, gaps filled with zeros (oldest first)."""
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    start = now - timedelta(minutes=minutes - 1)
    rows = await db.fetch(
        "SELECT bucket_start, queries, failures_external, failures_user, p95_wall_s FROM connector_health_stats "
        "WHERE catalog = %s AND bucket_start >= %s ORDER BY bucket_start",
        catalog,
        start,
    )
    by_bucket = {r["bucket_start"]: r for r in rows}
    items = []
    for i in range(minutes):
        b = start + timedelta(minutes=i)
        r = by_bucket.get(b) or {}
        queries = int(r.get("queries") or 0)
        ext = int(r.get("failures_external") or 0)
        items.append(
            {
                "bucket": b.isoformat(),
                "queries": queries,
                "failures_external": ext,
                "failures_user": int(r.get("failures_user") or 0),
                "rate": error_rate(queries, ext),
                "p95_wall_s": float(r["p95_wall_s"]) if r.get("p95_wall_s") is not None else None,
            }
        )
    return {"catalog": catalog, "minutes": minutes, "items": items}


# ---------------------------------------------------------------- registry service


class ConnectorHealthService:
    """Registry service `connector_health`: error_rate(catalog, since, until); probe(catalog)."""

    def __init__(self, ctx: Ctx):
        self._ctx = ctx

    async def error_rate(self, catalog: str, since: datetime, until: datetime) -> dict[str, Any]:
        return await error_rate_window(self._ctx.db, normalize_catalog(catalog), since, until)

    async def probe(self, catalog: str) -> dict[str, Any]:
        return await probe_catalog(self._ctx, normalize_catalog(catalog))


async def startup(ctx: Ctx) -> None:
    ctx.registry.register("service", "connector_health", ConnectorHealthService(ctx))
