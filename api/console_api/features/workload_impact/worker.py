"""Worker (60s): roll failed dashboard / prod_app queries into 15-minute windows and drive incidents.

The window rollup is a rolling recompute over the last few hours (idempotent upserts), so it does not
depend on the classifier having run before this worker. Internal rows are excluded explicitly.
"""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from console_api.core.event_mapping import fqn, strip_meta

INTERVAL_S = 60.0
LOOKBACK = "3 hours"
ACTIVE_WINDOW = "45 minutes"  # windows (15 min bins) overlapping the last 30 minutes
QUIET_MINUTES = 30
MIN_FAILURES = 2
ANOMALY_CODE = "SLOWER_THAN_BASELINE"
STALE_CODE = "STALE_SOURCE"  # a consumer read a table that is held / failed upstream or past its freshness SLA
RESOLVE_NOTE = "auto-resolved"

_FAIL_SELECT = """
SELECT e.query_id, e.end_time, e.user_name, e.tables, e.fingerprint,
       e.sql, e.catalog, e.schema_name,
       COALESCE(v.app_name, e.source, 'unknown') AS app_name, v.workload_type,
       {code} AS error_code
  FROM query_events_completed e
  JOIN workload_classifier_v v ON v.query_id = e.query_id
 {extra_join}
 WHERE NOT e.internal
   AND v.workload_type IN ('dashboard', 'prod_app')
   AND e.end_time > now() - interval '{lookback}'
   AND {cond}
 ORDER BY e.end_time
"""

BIN = timedelta(minutes=15)


def _bin(ts: datetime) -> datetime:
    epoch = ts.timestamp()
    return datetime.fromtimestamp(epoch - epoch % BIN.total_seconds(), tz=UTC)


def tables_from_sql(sql: str | None, catalog: str | None, schema: str | None) -> list[str]:
    """Table names referenced by a statement (sqlglot, trino dialect), qualified with the session catalog/schema.

    Trino's event listener omits metadata.tables for queries that fail at analysis (e.g. COLUMN_NOT_FOUND),
    so the SQL text is the only source of which tables a failed dashboard query touched.
    """
    if not sql:
        return []
    try:
        import sqlglot
        from sqlglot import exp

        tree = sqlglot.parse_one(sql, read="trino")
        ctes = {c.alias.lower() for c in tree.find_all(exp.CTE) if c.alias}
        out: list[str] = []
        for t in tree.find_all(exp.Table):
            if not t.name or (not t.db and t.name.lower() in ctes):
                continue
            cat, sch = t.catalog or catalog, t.db or schema
            if not cat or not sch:
                continue
            f = fqn(cat, sch, strip_meta(t.name)[0])
            if f not in out:
                out.append(f)
        return out
    except Exception:
        return []


def group_windows(rows: list[dict[str, Any]], anomaly: bool = False) -> list[dict[str, Any]]:
    """Group failed-query rows by (app, error, 15-min window)."""
    out: dict[tuple[str, str, datetime], dict[str, Any]] = {}
    for r in rows:
        key = (r["app_name"], r["error_code"], _bin(r["end_time"]))
        w = out.setdefault(
            key,
            {
                "app_name": key[0], "error_code": key[1], "window_start": key[2], "failures": 0,
                "users": set(), "tables": set(), "fingerprints": set(), "workload_type": "dashboard",
                "sample_query_id": None, "last_failure_at": None,
            },
        )
        w["failures"] += 1
        if r.get("user_name"):
            w["users"].add(r["user_name"])
        tables = r.get("tables") or tables_from_sql(r.get("sql"), r.get("catalog"), r.get("schema_name"))
        w["tables"].update(tables)
        if r.get("fingerprint") and not anomaly:
            w["fingerprints"].add(r["fingerprint"])
        if r["workload_type"] == "prod_app":
            w["workload_type"] = "prod_app"
        if w["last_failure_at"] is None or r["end_time"] >= w["last_failure_at"]:
            w["last_failure_at"] = r["end_time"]
            w["sample_query_id"] = r["query_id"]
    return list(out.values())


_VERSION_SUFFIX = re.compile(r"__v\d+$")

_STALE_SQL = (
    "SELECT fqn FROM freshness_sla_status WHERE state = 'breached' "
    "UNION SELECT o AS fqn FROM incidents_open i, jsonb_array_elements_text("
    "CASE WHEN jsonb_typeof(i.detail -> 'outputs') = 'array' THEN i.detail -> 'outputs' ELSE '[]'::jsonb END) o "
    "WHERE i.kind IN ('run_failed', 'refresh_failed')"
)

_CONSUMER_SELECT = """
SELECT e.query_id, e.end_time, e.user_name, e.tables, e.fingerprint,
       COALESCE(v.app_name, e.source, 'unknown') AS app_name, v.workload_type
  FROM query_events_completed e
  JOIN workload_classifier_v v ON v.query_id = e.query_id
 WHERE NOT e.internal
   AND v.workload_type IN ('dashboard', 'prod_app')
   AND e.state = 'FINISHED'
   AND e.end_time > now() - interval '{lookback}'
 ORDER BY e.end_time
"""


def norm_table(fqn: str) -> str:
    """Lower-case a table name and drop the managed-MV version suffix (exec_kpi__v6 -> exec_kpi)."""
    return _VERSION_SUFFIX.sub("", fqn.strip().lower())


def stale_reads(rows: list[dict[str, Any]], stale: set[str]) -> list[dict[str, Any]]:
    """Successful consumer queries that read a stale table; each row's `tables` is narrowed to the stale ones."""
    keys = {norm_table(t) for t in stale}
    out: list[dict[str, Any]] = []
    for r in rows:
        hit = [t for t in (r.get("tables") or []) if norm_table(t) in keys]
        if hit:
            out.append({**r, "tables": hit, "error_code": STALE_CODE})
    return out


def stale_cleared(read_tables: list[str], stale: set[str]) -> bool:
    """True when none of the tables a consumer read while they were stale is stale any more."""
    keys = {norm_table(t) for t in stale}
    return bool(read_tables) and not any(norm_table(t) in keys for t in read_tables)


async def stale_tables(db: Any) -> set[str]:
    """Tables whose data is known stale: breached freshness SLAs and outputs of open failed runs / refreshes."""
    return {str(r["fqn"]) for r in await db.fetch(_STALE_SQL)}


UPSERT = """
INSERT INTO workload_impact_windows
    (app_name, error_code, window_start, failures, users, tables, workload_type, sample_query_id, last_failure_at,
     fingerprints, updated_at)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
ON CONFLICT (app_name, error_code, window_start) DO UPDATE SET
    failures = EXCLUDED.failures, users = EXCLUDED.users, tables = EXCLUDED.tables,
    workload_type = EXCLUDED.workload_type, sample_query_id = EXCLUDED.sample_query_id,
    last_failure_at = EXCLUDED.last_failure_at, fingerprints = EXCLUDED.fingerprints, updated_at = now()
"""


def dedup_key(app: str, error: str) -> str:
    return f"wi:{app}:{error}"


async def rollup_windows(ctx: Any) -> int:
    """Recompute failure windows (and slower anomalies, when the anomalies feature is present)."""
    db = ctx.db
    queries = [
        (
            _FAIL_SELECT.format(
                code="COALESCE(e.error_code, 'UNKNOWN')", extra_join="", lookback=LOOKBACK, cond="e.state = 'FAILED'"
            ),
            False,
        )
    ]
    if await db.fetchval("SELECT to_regclass('anomalies_open') IS NOT NULL"):
        queries.append(
            (
                _FAIL_SELECT.format(
                    code=f"'{ANOMALY_CODE}'",
                    extra_join="JOIN anomalies_open an ON an.query_id = e.query_id",
                    lookback=LOOKBACK,
                    cond="an.direction = 'slower'",
                ),
                True,
            )
        )
    batches = [group_windows(await db.fetch(sql), anomaly) for sql, anomaly in queries]
    stale = await stale_tables(db)
    if stale:  # consumers whose queries succeed but read held / stale data
        rows = await db.fetch(_CONSUMER_SELECT.format(lookback=LOOKBACK))
        batches.append(group_windows(stale_reads(rows, stale), anomaly=True))
    n = 0
    for windows in batches:
        for w in windows:
            await db.execute(
                UPSERT,
                w["app_name"], w["error_code"], w["window_start"], w["failures"], sorted(w["users"]),
                sorted(w["tables"]), w["workload_type"], w["sample_query_id"], w["last_failure_at"],
                sorted(w["fingerprints"]),
            )
            n += 1
    await db.execute("DELETE FROM workload_impact_windows WHERE window_start < now() - interval '7 days'")
    await db.execute("DELETE FROM workload_impact_resolved WHERE resolved_at < now() - interval '7 days'")
    return n


async def _recent(ctx: Any) -> list[dict[str, Any]]:
    """Per (app, error) totals over the active windows."""
    rows = await ctx.db.fetch(
        "SELECT app_name, error_code, failures, users, tables, workload_type, sample_query_id, last_failure_at "
        f"FROM workload_impact_windows WHERE window_start > now() - interval '{ACTIVE_WINDOW}' "
        "ORDER BY last_failure_at"
    )
    agg: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        a = agg.setdefault(
            (r["app_name"], r["error_code"]),
            {"app_name": r["app_name"], "error_code": r["error_code"], "failures": 0, "users": set(),
             "tables": set(), "workload_type": "dashboard", "sample_query_id": None, "last_failure_at": None},
        )
        lf = r["last_failure_at"]
        if lf is not None and (a["last_failure_at"] is None or lf > a["last_failure_at"]):
            a["last_failure_at"] = lf
        a["failures"] += int(r["failures"])
        a["users"].update(r["users"] or [])
        a["tables"].update(r["tables"] or [])
        if r["workload_type"] == "prod_app":
            a["workload_type"] = "prod_app"
        a["sample_query_id"] = r["sample_query_id"]
    return list(agg.values())


async def open_incidents(ctx: Any, svc: Any) -> list[str]:
    """Open (or bump) incidents for fingerprints over threshold. Returns the dedup keys fired."""
    fired_keys: list[str] = []
    state = {
        (s["app_name"], s["error_code"]): int(s["fired"])
        for s in await ctx.db.fetch("SELECT app_name, error_code, fired FROM workload_impact_state")
    }
    resolved_at = {
        (s["app_name"], s["error_code"]): s["resolved_at"]
        for s in await ctx.db.fetch("SELECT app_name, error_code, resolved_at FROM workload_impact_resolved")
    }
    for r in await _recent(ctx):
        app, err, total = r["app_name"], r["error_code"], int(r["failures"])
        prod = r["workload_type"] == "prod_app"
        prior = state.get((app, err))
        if prior is None:
            res = resolved_at.get((app, err))
            if res is not None and (r["last_failure_at"] is None or r["last_failure_at"] <= res):
                continue  # only failures already seen before the incident resolved
            threshold = 1 if (prod or err in (ANOMALY_CODE, STALE_CODE)) else MIN_FAILURES
            if total < threshold:
                continue
            prior = 0
        delta = total - prior
        if delta <= 0:
            continue
        key = dedup_key(app, err)
        if err == ANOMALY_CODE:
            title = f"{app} running slower than baseline"
        elif err == STALE_CODE:
            title = f"{app} reading stale data: {', '.join(sorted(r['tables'])[:3])}"
        else:
            title = f"{app} failing: {err}"
        detail = {
            "failure_count": total,
            "affected_users": sorted(r["users"] or []),
            "tables": sorted(r["tables"] or []),
            "sample_query_id": r["sample_query_id"],
            "app_name": app,
            "error_code": err,
            "workload_type": r["workload_type"],
        }
        for _ in range(delta):  # incidents.count mirrors the number of failures seen
            await svc.open(
                kind="workload_impact",
                title=title,
                severity="critical" if prod else "warning",
                detail=detail,
                dedup_key=key,
                source_feature="workload_impact",
            )
        await ctx.db.execute(
            "DELETE FROM workload_impact_resolved WHERE app_name = %s AND error_code = %s", app, err
        )
        await ctx.db.execute(
            "INSERT INTO workload_impact_state (app_name, error_code, fired, workload_type) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (app_name, error_code) DO UPDATE SET fired = EXCLUDED.fired, "
            "workload_type = EXCLUDED.workload_type",
            app, err, total, r["workload_type"],
        )
        fired_keys.append(key)
    return fired_keys


async def resolve_quiet(ctx: Any, svc: Any) -> list[str]:
    """Resolve incidents with no failure for 30 min, or a later success of the same fingerprint."""
    resolved: list[str] = []
    stale_now: set[str] | None = None
    rows = await ctx.db.fetch(
        "SELECT s.app_name, s.error_code, "
        "(SELECT max(last_failure_at) FROM workload_impact_windows w "
        "  WHERE w.app_name = s.app_name AND w.error_code = s.error_code) AS last_failure_at "
        "FROM workload_impact_state s"
    )
    for r in rows:
        app, err, last = r["app_name"], r["error_code"], r["last_failure_at"]
        reason = None
        quiet = await ctx.db.fetchval(
            "SELECT %s::timestamptz IS NULL OR %s::timestamptz < now() - make_interval(mins => %s)",
            last, last, QUIET_MINUTES,
        )
        if quiet:
            reason = f"no failures for {QUIET_MINUTES} minutes"
        elif err == STALE_CODE:
            # stale-data incidents end when the data is fresh again, not only after a quiet period
            if stale_now is None:
                stale_now = await stale_tables(ctx.db)
            read = await ctx.db.fetchval(
                "SELECT array_agg(DISTINCT t) FROM workload_impact_windows w, unnest(w.tables) t "
                "WHERE w.app_name = %s AND w.error_code = %s AND w.window_start > now() - interval '24 hours'",
                app, err,
            )
            if stale_cleared(list(read or []), stale_now):
                reason = "the stale tables are fresh again"
        elif err not in (ANOMALY_CODE, STALE_CODE):
            ok = await ctx.db.fetchval(
                "SELECT EXISTS (SELECT 1 FROM query_events_completed e WHERE NOT e.internal AND e.state = 'FINISHED' "
                "AND e.end_time > %s AND e.fingerprint IN (SELECT unnest(fingerprints) FROM workload_impact_windows "
                "WHERE app_name = %s AND error_code = %s AND window_start > now() - interval '24 hours'))",
                last, app, err,
            )
            if ok:
                reason = "a query with the same fingerprint succeeded"
        if reason:
            key = dedup_key(app, err)
            await svc.resolve(dedup_key=key, resolution=f"{RESOLVE_NOTE}: {reason}")
            await ctx.db.execute(
                "DELETE FROM workload_impact_state WHERE app_name = %s AND error_code = %s", app, err
            )
            await ctx.db.execute(
                "INSERT INTO workload_impact_resolved (app_name, error_code, resolved_at) VALUES (%s, %s, now()) "
                "ON CONFLICT (app_name, error_code) DO UPDATE SET resolved_at = now()",
                app, err,
            )
            resolved.append(key)
    return resolved


async def tick(ctx: Any) -> dict[str, Any]:
    svc = ctx.registry.service("incidents")
    if svc is None:
        return {"skipped": True}
    windows = await rollup_windows(ctx)
    opened = await open_incidents(ctx, svc)
    resolved = await resolve_quiet(ctx, svc)
    return {"windows": windows, "opened": opened, "resolved": resolved}


async def run(ctx: Any) -> None:
    while True:
        try:
            await tick(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("workload_impact tick failed; retrying")
        await asyncio.sleep(INTERVAL_S)
