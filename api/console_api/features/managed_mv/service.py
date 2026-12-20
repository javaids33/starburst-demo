"""Managed materialized views: definitions, versioned refresh (CTAS + view swap), staleness.

Layout in Trino for an MV `c.s.n` at live version N: physical table `c.s.n__vN` and the view `c.s.n`
(`SELECT * FROM c.s.n__vN`). A refresh builds `n__v<N+1>`, swaps the view atomically, then drops old versions.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Any

import sqlglot
from sqlglot import exp

from ...core import comments
from ...core.db import Jsonb
from ...core.sqlsafe import fqn as make_fqn
from ...core.sqlsafe import meta_table, qualified, quote_ident, sql_literal, validate_ident
from ...core.tags import console_tags

log = logging.getLogger("console.managed_mv")

SOURCE = "console-managed_mv"
INTERNAL_SOURCE = "console-internal"
MODES = ("replace", "append_incremental")
SNAPSHOT_POLL_S = 10.0
SNAPSHOT_POLL_STEP_S = 0.5
DEF_FIELDS = (
    "definition_sql", "refresh_mode", "incremental_key", "owner", "team", "description", "keep_versions",
)
_LOCKS: dict[int, asyncio.Lock] = {}


class MvError(ValueError):
    """Invalid MV spec (HTTP 422)."""


class Conflict(Exception):
    """Duplicate MV (HTTP 409)."""


class NotFound(KeyError):
    pass


# ------------------------------------------------------------------ naming helpers
def view_fqn(d: dict[str, Any]) -> str:
    return make_fqn(d["catalog"], d["schema_name"], d["name"])


def physical_name(d: dict[str, Any], version: int) -> str:
    return f"{d['name']}__v{int(version)}"


def physical_fqn(d: dict[str, Any], version: int) -> str:
    return make_fqn(d["catalog"], d["schema_name"], physical_name(d, version))


def _q_view(d: dict[str, Any]) -> str:
    return qualified(d["catalog"], d["schema_name"], d["name"])


def _q_phys(d: dict[str, Any], version: int) -> str:
    return qualified(d["catalog"], d["schema_name"], physical_name(d, version))


def job_name(d: dict[str, Any]) -> str:
    return f"mv.{view_fqn(d)}"


def shape(d: dict[str, Any]) -> dict[str, Any]:
    out = dict(d)
    out["fqn"] = view_fqn(d)
    out["schema"] = d["schema_name"]
    out["physical_fqn"] = physical_fqn(d, d["live_version"]) if d["live_version"] else None
    if d.get("job_id") is not None:
        out["job_id"] = str(d["job_id"])
    out["depends_on"] = list(d.get("depends_on") or [])
    return out


# ------------------------------------------------------------------ validation
def validate_sql(sql: Any) -> str:
    if not isinstance(sql, str) or not sql.strip():
        raise MvError("definition_sql is required")
    text = sql.strip().rstrip(";").strip()
    try:
        trees = [t for t in sqlglot.parse(text, read="trino") if t is not None]
    except Exception as e:
        raise MvError(f"definition_sql does not parse: {e}") from e
    if len(trees) != 1 or not isinstance(trees[0], exp.Query):
        raise MvError("definition_sql must be a single SELECT statement")
    return text


def normalize_spec(spec: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    spec = dict(spec)
    if "schema" in spec and "schema_name" not in spec:
        spec["schema_name"] = spec.pop("schema")
    out: dict[str, Any] = {}
    for k in ("catalog", "schema_name", "name"):
        if k in spec or not partial:
            try:
                out[k] = validate_ident(str(spec.get(k) or "")).lower()
            except ValueError as e:
                raise MvError(f"{k}: {e}") from e
    if "definition_sql" in spec or not partial:
        out["definition_sql"] = validate_sql(spec.get("definition_sql"))
    if "refresh_mode" in spec or not partial:
        mode = spec.get("refresh_mode") or "replace"
        if mode not in MODES:
            raise MvError(f"refresh_mode must be one of {list(MODES)}")
        out["refresh_mode"] = mode
    if "incremental_key" in spec:
        key = spec["incremental_key"]
        if key in (None, ""):
            out["incremental_key"] = None
        else:
            try:
                out["incremental_key"] = validate_ident(str(key))
            except ValueError as e:
                raise MvError(f"incremental_key: {e}") from e
    if "keep_versions" in spec and spec["keep_versions"] is not None:
        try:
            kv = int(spec["keep_versions"])
        except (TypeError, ValueError) as e:
            raise MvError("keep_versions must be an integer") from e
        if kv < 1:
            raise MvError("keep_versions must be >= 1")
        out["keep_versions"] = kv
    for k in ("owner", "team", "description"):
        if k in spec:
            out[k] = spec[k]
    if "refresh_cron" in spec:
        out["refresh_cron"] = spec["refresh_cron"]
    return out


def _check_mode(spec: dict[str, Any]) -> None:
    if spec.get("refresh_mode") == "append_incremental" and not spec.get("incremental_key"):
        raise MvError("append_incremental needs incremental_key")


# ------------------------------------------------------------------ dependencies
def _sqlglot_tables(sql: str, catalog: str, schema: str) -> list[str]:
    try:
        tree = sqlglot.parse_one(sql, read="trino")
    except Exception:
        return []
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    out: list[str] = []
    for t in tree.find_all(exp.Table):
        if not t.name or (not t.db and t.name.lower() in ctes):
            continue
        f = make_fqn(t.catalog or catalog, t.db or schema, t.name)
        if f not in out:
            out.append(f)
    return out


async def compute_depends_on(ctx: Any, d: dict[str, Any]) -> list[str]:
    """EXPLAIN (TYPE IO, FORMAT JSON) inputs; falls back to a sqlglot parse."""
    fallback = _sqlglot_tables(d["definition_sql"], d["catalog"], d["schema_name"])
    if ctx.trino is None:
        return fallback
    try:
        res = await ctx.trino.execute_checked(
            f"EXPLAIN (TYPE IO, FORMAT JSON) {d['definition_sql']}",
            user=d.get("owner") or None, source=INTERNAL_SOURCE, catalog=d["catalog"], schema=d["schema_name"],
        )
        doc = json.loads(res.rows[0][0])
        out: list[str] = []
        for i in doc.get("inputTableColumnInfos") or []:
            t = i.get("table") or {}
            st = t.get("schemaTable") or {}
            if t.get("catalog") and st.get("schema") and st.get("table"):
                f = make_fqn(t["catalog"], st["schema"], st["table"])
                if f not in out:
                    out.append(f)
        return await _logical_names(ctx, out) or fallback
    except Exception as e:
        log.debug("EXPLAIN IO failed, using parse fallback: %s", e)
        return fallback


_PHYS_RE = re.compile(r"^(?P<view>.+)__v\d+$")


async def _logical_names(ctx: Any, fqns: list[str]) -> list[str]:
    """EXPLAIN IO expands managed-MV views to their live `<name>__vN` table; map those back to the MV's view fqn
    so depends_on names the MV (mv_groups closures and staleness follow MVs, not a physical version)."""
    if not any(_PHYS_RE.match(f) for f in fqns):
        return fqns
    rows = await ctx.db.fetch("SELECT catalog, schema_name, name FROM managed_mv_defs")
    views = {view_fqn(r) for r in rows}
    out: list[str] = []
    for f in fqns:
        m = _PHYS_RE.match(f)
        name = m.group("view") if m and m.group("view") in views else f
        if name not in out:
            out.append(name)
    return out


# ------------------------------------------------------------------ registry-facing reads
async def get_def(db: Any, mv_id: Any) -> dict[str, Any] | None:
    """MV row by integer id or by fqn."""
    s = str(mv_id)
    if s.isdigit():
        return await db.fetchrow("SELECT * FROM managed_mv_defs WHERE id = %s", int(s))
    parts = s.lower().split(".")
    if len(parts) != 3:
        return None
    return await db.fetchrow(
        "SELECT * FROM managed_mv_defs WHERE catalog = %s AND schema_name = %s AND name = %s", *parts
    )


async def require_def(db: Any, mv_id: Any) -> dict[str, Any]:
    d = await get_def(db, mv_id)
    if d is None:
        raise NotFound(str(mv_id))
    return d


# ------------------------------------------------------------------ job + schedule plumbing
def _job_spec(d: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": job_name(d),
        "description": f"Refresh managed materialized view {view_fqn(d)}",
        "owner": d.get("owner"), "team": d.get("team"),
        "retries": 0, "retry_backoff_s": 0, "timeout_s": 3600,
        "catalog": d["catalog"], "schema_name": d["schema_name"],
        "generated": True, "generated_by": "managed_mv",
        "labels": {"managed_mv": "true"},
        "statements": [{"kind": "action", "action": "managed_mv.refresh", "args": {"mv_id": d["id"]}}],
    }


async def _ensure_job(ctx: Any, d: dict[str, Any]) -> str | None:
    jobs = ctx.registry.service("jobs")
    if jobs is None:
        return None
    if d.get("job_id") is not None and await jobs.get_job(d["job_id"]) is not None:
        return str(d["job_id"])
    spec = _job_spec(d)
    existing = await jobs.get_job(spec["name"])
    if existing is not None:
        jid = str(existing["id"])
    else:
        jid = await jobs.create_job(spec)
    await ctx.db.execute("UPDATE managed_mv_defs SET job_id = %s WHERE id = %s", uuid.UUID(jid), d["id"])
    return jid


async def set_schedule(ctx: Any, d: dict[str, Any], cron: str | None) -> None:
    sched = ctx.registry.service("schedules")
    if sched is None:
        if cron:
            ctx.log.warning("schedules unavailable; refresh_cron for %s not applied", view_fqn(d))
        return
    if cron:
        await sched.upsert_for_target("mv", d["id"], cron, target_name=view_fqn(d), owner=d.get("owner"))
    else:
        await sched.pause_for_target("mv", d["id"])


# ------------------------------------------------------------------ CRUD
async def create_mv(ctx: Any, spec: dict[str, Any], created_by: str | None = None) -> dict[str, Any]:
    cron = spec.get("refresh_cron")
    s = normalize_spec(spec)
    s.pop("refresh_cron", None)
    s.setdefault("owner", created_by)
    s.setdefault("keep_versions", 2)
    _check_mode(s)
    if await ctx.db.fetchval(
        "SELECT 1 FROM managed_mv_defs WHERE catalog = %s AND schema_name = %s AND name = %s",
        s["catalog"], s["schema_name"], s["name"],
    ):
        raise Conflict(f"managed MV {s['catalog']}.{s['schema_name']}.{s['name']} already exists")
    s["depends_on"] = await compute_depends_on(ctx, s)
    live = int(spec.get("live_version") or 0)
    cols = list(s)
    row = await ctx.db.fetchrow(
        f"INSERT INTO managed_mv_defs ({', '.join(cols)}, live_version) "
        f"VALUES ({', '.join(['%s'] * len(cols))}, %s) RETURNING *",
        *[s[c] for c in cols], live,
    )
    assert row is not None
    await _ensure_job(ctx, row)
    if cron:
        await set_schedule(ctx, row, cron)
    return shape(await require_def(ctx.db, row["id"]))


async def update_mv(ctx: Any, mv_id: Any, spec: dict[str, Any]) -> dict[str, Any]:
    d = await require_def(ctx.db, mv_id)
    patch = {k: v for k, v in spec.items() if k not in ("catalog", "schema", "schema_name", "name")}
    s = normalize_spec(patch, partial=True)
    cron_given = "refresh_cron" in s
    cron = s.pop("refresh_cron", None)
    merged = {**d, **s}
    _check_mode(merged)
    if "definition_sql" in s and s["definition_sql"] != d["definition_sql"]:
        s["depends_on"] = await compute_depends_on(ctx, merged)
    if s:
        cols = list(s)
        await ctx.db.execute(
            f"UPDATE managed_mv_defs SET {', '.join(c + ' = %s' for c in cols)}, updated_at = now() WHERE id = %s",
            *[s[c] for c in cols], d["id"],
        )
    if cron_given:
        await set_schedule(ctx, d, cron)
    if any(k in s for k in ("owner", "team")):
        jobs = ctx.registry.service("jobs")
        if jobs is not None and d.get("job_id") is not None:
            await jobs.update_job(d["job_id"], {k: s[k] for k in ("owner", "team") if k in s})
    return shape(await require_def(ctx.db, d["id"]))


async def delete_mv(ctx: Any, mv_id: Any, drop_objects: bool = True, user: str | None = None) -> bool:
    d = await get_def(ctx.db, mv_id)
    if d is None:
        return False
    sched = ctx.registry.service("schedules")
    if sched is not None:
        try:
            await sched.pause_for_target("mv", d["id"])
        except Exception:
            log.warning("pausing schedule of mv %s failed", d["id"], exc_info=True)
        try:
            # Remove (not just pause) the MV's schedules: their name is derived from the view fqn, so a
            # leftover row would collide (unique name) when the MV is re-created with a new id.
            await ctx.db.execute(
                "DELETE FROM schedules_schedules WHERE target_type = 'mv' AND target_id = %s", str(d["id"])
            )
        except Exception:
            log.warning("deleting schedule of mv %s failed", d["id"], exc_info=True)
    if drop_objects and ctx.trino is not None:
        kw = {"user": user or d.get("owner"), "source": SOURCE}
        try:
            await ctx.trino.execute_checked(f"DROP VIEW IF EXISTS {_q_view(d)}", **kw)
        except Exception:
            log.warning("drop view %s failed", view_fqn(d), exc_info=True)
        for v in await _physical_versions(ctx, d):
            try:
                await ctx.trino.execute_checked(f"DROP TABLE IF EXISTS {_q_phys(d, v)}", **kw)
            except Exception:
                log.warning("drop %s failed", physical_fqn(d, v), exc_info=True)
    if d.get("job_id") is not None:
        # generated jobs cannot be deleted through the jobs API; managed_mv owns this one
        await ctx.db.execute("DELETE FROM jobs_jobs WHERE id = %s AND generated_by = 'managed_mv'", d["job_id"])
    await ctx.db.execute("DELETE FROM managed_mv_defs WHERE id = %s", d["id"])
    return True


# ------------------------------------------------------------------ Trino helpers
async def _physical_versions(ctx: Any, d: dict[str, Any]) -> list[int]:
    """Versions of `name__v<N>` that exist in the schema, ascending."""
    esc = "\\"
    pattern = d["name"].replace("_", esc + "_") + esc + "_" + esc + "_v%"
    res = await ctx.trino.execute_checked(
        f"SHOW TABLES FROM {quote_ident(d['catalog'])}.{quote_ident(d['schema_name'])} "
        f"LIKE {sql_literal(pattern)} ESCAPE {sql_literal(esc)}",
        user=d.get("owner") or None, source=INTERNAL_SOURCE,
    )
    pat = re.compile("^" + re.escape(d["name"]) + r"__v(\d+)$")
    out = []
    for r in res.rows:
        m = pat.match(str(r[0]))
        if m:
            out.append(int(m.group(1)))
    return sorted(out)


async def _existing_comment(ctx: Any, d: dict[str, Any]) -> str | None:
    try:
        res = await ctx.trino.execute_checked(
            "SELECT comment FROM system.metadata.table_comments "
            f"WHERE catalog_name = {sql_literal(d['catalog'])} AND schema_name = {sql_literal(d['schema_name'])} "
            f"AND table_name = {sql_literal(d['name'])}",
            source=INTERNAL_SOURCE,
        )
        return res.rows[0][0] if res.rows else None
    except Exception:
        return None


async def head_snapshot(ctx: Any, f: str) -> int | None:
    """Current snapshot id of a source table (None for non-Iceberg tables / views / errors)."""
    parts = f.split(".")
    if len(parts) != 3:
        return None
    try:
        res = await ctx.trino.execute_checked(
            f"SELECT snapshot_id FROM {meta_table(parts[0], parts[1], parts[2], 'snapshots')} "
            "ORDER BY committed_at DESC LIMIT 1",
            source=INTERNAL_SOURCE,
        )
    except Exception:
        return None
    return int(res.rows[0][0]) if res.rows and res.rows[0][0] is not None else None


async def _heads(ctx: Any, fqns: list[str]) -> dict[str, int | None]:
    if ctx.trino is None:
        return {f: None for f in fqns}
    vals = await asyncio.gather(*(head_snapshot(ctx, f) for f in fqns))
    return dict(zip(fqns, vals, strict=True))


async def source_snapshots(ctx: Any, d: dict[str, Any], query_id: str | None) -> dict[str, int]:
    """Snapshot ids the CTAS read: query_events.io_inputs (poll <= 10s), else head of $snapshots."""
    snaps: dict[str, int] = {}
    if query_id:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SNAPSHOT_POLL_S
        while True:
            try:
                row = await ctx.db.fetchrow("SELECT io_inputs FROM query_events WHERE query_id = %s", query_id)
            except Exception:
                row = None
            ios = row.get("io_inputs") if row else None
            if isinstance(ios, str):
                ios = json.loads(ios)
            if ios:
                for i in ios:
                    if i.get("meta_kind") is None and i.get("snapshotId") is not None and i.get("fqn"):
                        snaps[str(i["fqn"]).lower()] = int(i["snapshotId"])
                if snaps:
                    return snaps
            if loop.time() >= deadline:
                break
            await asyncio.sleep(SNAPSHOT_POLL_STEP_S)
    heads = await _heads(ctx, list(d.get("depends_on") or []))
    return {k: v for k, v in heads.items() if v is not None}


# ------------------------------------------------------------------ refresh
def _scalar(res: Any) -> int | None:
    try:
        return int(res.rows[0][0])
    except Exception:
        return None


async def _stamp_comment(ctx: Any, d: dict[str, Any], kw: dict[str, Any]) -> None:
    base = await _existing_comment(ctx, d)
    if base is None:
        base = d.get("description")
    text = comments.merge_tail(base, {"mv": True, "last_refreshed": datetime.now(UTC).isoformat(timespec="seconds")})
    await ctx.trino.execute_checked(f"COMMENT ON VIEW {_q_view(d)} IS {sql_literal(text)}", **kw)


async def _register_kinds(ctx: Any, d: dict[str, Any], refreshed: tuple[str | None, str | None] | None = None) -> None:
    """refreshed = (user, query_id) of a refresh that just swapped in new data: stamps the view's freshness, since
    the view itself is never written (its last change is the refresh, not its newest upstream)."""
    f = view_fqn(d)
    fresh = ctx.registry.service("freshness")
    if fresh is not None:
        if refreshed is not None and hasattr(fresh, "upsert_event"):
            try:
                await fresh.upsert_event(f, datetime.now(UTC), refreshed[0], refreshed[1])
            except Exception:
                log.warning("freshness stamp of %s failed", f, exc_info=True)
        try:
            await fresh.set_kind(f, "mv")
        except Exception:
            log.warning("freshness.set_kind(%s) failed", f, exc_info=True)
    try:  # lineage keeps a kind per node; ingest never downgrades 'mv'
        await ctx.db.execute(
            "INSERT INTO lineage_nodes (id, kind, first_seen, last_seen) VALUES (%s, 'mv', now(), now()) "
            "ON CONFLICT (id) DO UPDATE SET kind = 'mv'",
            f,
        )
    except Exception:
        log.debug("lineage node kind update skipped", exc_info=True)


async def _incident(ctx: Any, d: dict[str, Any], error: str | None) -> None:
    svc = ctx.registry.service("incidents")
    if svc is None:
        return
    f = view_fqn(d)
    try:
        if error is None:
            await svc.resolve(dedup_key=f"mv:{f}", resolution="refresh succeeded")
        else:
            await svc.open(
                "refresh_failed", f"Refresh of materialized view {f} failed", "warning", fqn=f,
                detail={"mv_id": d["id"], "error": error,
                        **{k: v for k, v in (("owner", d.get("owner")), ("team", d.get("team"))) if v}},
                dedup_key=f"mv:{f}", source_feature="managed_mv",
            )
    except Exception:
        log.warning("incident update for %s failed", f, exc_info=True)


async def _drop_old(ctx: Any, d: dict[str, Any], newest: int, kw: dict[str, Any]) -> None:
    try:
        versions = await _physical_versions(ctx, d)
    except Exception:
        log.warning("listing versions of %s failed", view_fqn(d), exc_info=True)
        return
    cutoff = newest - int(d["keep_versions"])
    for v in versions:
        if v <= cutoff:
            try:
                await ctx.trino.execute_checked(f"DROP TABLE IF EXISTS {_q_phys(d, v)}", **kw)
            except Exception:
                log.warning("dropping old version %s failed", physical_fqn(d, v), exc_info=True)


async def _do_replace(ctx: Any, d: dict[str, Any], kw: dict[str, Any]) -> tuple[int, str, int | None, str | None]:
    """-> (new_version, physical_table, rows, query_id). Raises on failure (previous version stays live)."""
    new = int(d["live_version"]) + 1
    target = _q_phys(d, new)
    await ctx.trino.execute_checked(f"DROP TABLE IF EXISTS {target}", **kw)  # leftover of a failed attempt
    try:
        res = await ctx.trino.execute_checked(f"CREATE TABLE {target} AS {d['definition_sql']}", **kw)
        rows, qid = _scalar(res), res.query_id
        await ctx.trino.execute_checked(f"CREATE OR REPLACE VIEW {_q_view(d)} AS SELECT * FROM {target}", **kw)
    except BaseException:
        try:
            await ctx.trino.execute_checked(f"DROP TABLE IF EXISTS {target}", **kw)
        except Exception:
            log.warning("cleanup of %s failed", target, exc_info=True)
        raise
    return new, physical_name(d, new), rows, qid


async def _do_append(ctx: Any, d: dict[str, Any], kw: dict[str, Any]) -> tuple[int, str, int | None, str | None]:
    live = int(d["live_version"])
    phys = _q_phys(d, live)
    key = quote_ident(d["incremental_key"])
    sub = f"(SELECT max({key}) FROM {phys})"
    res = await ctx.trino.execute_checked(
        f"INSERT INTO {phys} SELECT * FROM ({d['definition_sql']}) WHERE {sub} IS NULL OR {key} > {sub}", **kw
    )
    return live, physical_name(d, live), _scalar(res), res.query_id


async def refresh_now(ctx: Any, mv_id: Any, run: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run one refresh synchronously. Raises MvRefreshError on failure (previous version stays live)."""
    d = await require_def(ctx.db, mv_id)
    if ctx.trino is None:
        raise RuntimeError("trino client unavailable")
    lock = _LOCKS.setdefault(int(d["id"]), asyncio.Lock())
    if lock.locked():
        raise Conflict(f"a refresh of {view_fqn(d)} is already running")
    async with lock:
        d = await require_def(ctx.db, d["id"])
        run = run or {}
        user = run.get("run_as") or d.get("owner") or ctx.settings.trino_user
        kw: dict[str, Any] = {
            "user": user, "source": SOURCE, "catalog": d["catalog"], "schema": d["schema_name"],
            "client_tags": console_tags("managed_mv", mv=d["id"], run=run.get("id")),
        }
        run_uuid = None
        if run.get("id"):
            try:
                run_uuid = uuid.UUID(str(run["id"]))
            except ValueError:
                run_uuid = None
        append = d["refresh_mode"] == "append_incremental" and int(d["live_version"]) >= 1
        planned = int(d["live_version"]) if append else int(d["live_version"]) + 1
        rid = await ctx.db.fetchval(
            "INSERT INTO managed_mv_refreshes (mv_id, job_run_id, state, physical_table) "
            "VALUES (%s, %s, 'running', %s) RETURNING id",
            d["id"], run_uuid, physical_name(d, planned),
        )
        try:
            new, phys, rows, qid = await (_do_append if append else _do_replace)(ctx, d, kw)
            snaps = await source_snapshots(ctx, d, qid)
            await ctx.db.execute(
                "UPDATE managed_mv_defs SET live_version = %s, updated_at = now() WHERE id = %s", new, d["id"]
            )
            d["live_version"] = new
            await ctx.db.execute(
                "UPDATE managed_mv_refreshes SET state = 'succeeded', finished_at = now(), physical_table = %s, "
                "source_snapshots = %s, rows_written = %s WHERE id = %s",
                phys, Jsonb(snaps), rows, rid,
            )
        except Exception as e:
            msg = getattr(getattr(e, "error", None), "message", None) or str(e) or type(e).__name__
            await ctx.db.execute(
                "UPDATE managed_mv_refreshes SET state = 'failed', finished_at = now(), error = %s WHERE id = %s",
                msg, rid,
            )
            await _incident(ctx, d, msg)
            raise MvRefreshError(f"refresh of {view_fqn(d)} failed: {msg}") from e
        # post-swap housekeeping must not fail a refresh whose data is already live
        try:
            await _stamp_comment(ctx, d, kw)
        except Exception:
            log.warning("COMMENT ON VIEW %s failed", view_fqn(d), exc_info=True)
        if not append:
            await _drop_old(ctx, d, new, kw)
        await _register_kinds(ctx, d, (user, qid))
        await _incident(ctx, d, None)
        return {
            "refresh_id": rid, "fqn": view_fqn(d), "version": new, "physical_table": phys,
            "rows": rows, "source_snapshots": snaps, "outputs": [view_fqn(d)],
        }


class MvRefreshError(RuntimeError):
    pass


async def refresh_action(ctx: Any, args: dict[str, Any], run: dict[str, Any]) -> dict[str, Any]:
    """job_action 'managed_mv.refresh' {mv_id}."""
    if args.get("mv_id") is None:
        raise MvError("managed_mv.refresh needs mv_id")
    try:
        out = await refresh_now(ctx, args["mv_id"], run)
    except NotFound as e:
        raise MvError(f"managed MV {e.args[0]} no longer exists") from e
    return {"rows": out["rows"], "outputs": out["outputs"], "result": out}


async def enqueue_refresh(
    ctx: Any, mv_id: Any, trigger: str = "api", params: dict[str, Any] | None = None, run_as: str | None = None
) -> str:
    """Queue a run of the MV's job (the job publishes run.finished). Returns the job run id."""
    d = await require_def(ctx.db, mv_id)
    jobs = ctx.registry.service("jobs")
    if jobs is None:
        raise RuntimeError("jobs service unavailable")
    jid = await _ensure_job(ctx, d)
    return await jobs.enqueue_run(jid, trigger, params or {}, run_as or d.get("owner"))


async def schedule_target(ctx: Any, target_id: Any, params: dict[str, Any] | None, trigger: str) -> str:
    """schedules -> managed MV: queue the MV's job run."""
    return await enqueue_refresh(ctx, target_id, "cron" if trigger not in ("manual", "api", "dag", "data") else trigger,
                                 params)


# ------------------------------------------------------------------ staleness
_PHYS_SUFFIX = re.compile(r"__v\d+$")


def logical_source(fqn: str) -> str:
    """iceberg.s.t__v5 -> iceberg.s.t: a source that is itself a managed MV is read through its versioned table."""
    return _PHYS_SUFFIX.sub("", fqn.lower())


def _sid(v: Any) -> str | None:
    """Snapshot ids are int64: JSON numbers lose precision in JS, so they travel as strings."""
    return None if v is None else str(v)


async def _source_head(ctx: Any, name: str) -> int | None:
    head = await head_snapshot(ctx, name)
    if head is not None:
        return head
    up = await get_def(ctx.db, name)  # a managed MV: its logical name is a view, the data is the live version
    if up is not None and int(up["live_version"]) >= 1:
        return await head_snapshot(ctx, physical_fqn(up, int(up["live_version"])))
    return None


async def staleness(ctx: Any, mv_id: Any) -> dict[str, Any]:
    d = await require_def(ctx.db, mv_id)
    last = await ctx.db.fetchrow(
        "SELECT source_snapshots, finished_at FROM managed_mv_refreshes "
        "WHERE mv_id = %s AND state = 'succeeded' ORDER BY id DESC LIMIT 1", d["id"],
    )
    stored: dict[str, Any] = {}
    if last:
        raw = last["source_snapshots"] or {}
        if isinstance(raw, str):
            raw = json.loads(raw)
        stored = {logical_source(k): v for k, v in raw.items()}  # one row per source, not per physical version
    names = list(dict.fromkeys([*(logical_source(n) for n in (d.get("depends_on") or [])), *stored]))
    if ctx.trino is None:
        heads: dict[str, int | None] = {n: None for n in names}
    else:
        vals = await asyncio.gather(*(_source_head(ctx, n) for n in names))
        heads = dict(zip(names, vals, strict=True))
    sources = [{"fqn": n, "stored": _sid(stored.get(n)), "head": _sid(heads.get(n))} for n in names]
    changed = any(s["head"] is not None and (s["stored"] is None or s["stored"] != s["head"]) for s in sources)
    stale = last is None or changed
    latest = await ctx.db.fetchrow(
        "SELECT state, finished_at, error FROM managed_mv_refreshes WHERE mv_id = %s ORDER BY id DESC LIMIT 1", d["id"],
    )
    last_failure = None
    if latest and latest.get("state") == "failed":
        last_failure = {"at": latest.get("finished_at"), "error": latest.get("error")}
    return {
        "stale": bool(stale or last_failure), "sources_changed": bool(changed), "sources": sources,
        "last_refreshed_at": last["finished_at"] if last else None,
        "live_version": d.get("live_version"), "last_failure": last_failure,
    }


# ------------------------------------------------------------------ registry service
class ManagedMvService:
    """Registered as service 'managed_mv'."""

    def __init__(self, ctx: Any):
        self.ctx = ctx

    async def get(self, fqn: str) -> dict[str, Any] | None:
        d = await get_def(self.ctx.db, fqn)
        return shape(d) if d else None

    async def staleness(self, mv_id: Any) -> dict[str, Any]:
        return await staleness(self.ctx, mv_id)

    async def refresh(self, mv_id: Any, trigger: str = "api") -> str:
        return await enqueue_refresh(self.ctx, mv_id, trigger)

    async def managed_fqns(self) -> list[str]:
        defs = await self.ctx.db.fetch("SELECT * FROM managed_mv_defs")
        out: set[str] = set()
        for d in defs:
            out.add(view_fqn(d))
            for v in range(1, int(d["live_version"]) + 2):
                out.add(physical_fqn(d, v))
        rows = await self.ctx.db.fetch(
            "SELECT d.catalog, d.schema_name, r.physical_table FROM managed_mv_refreshes r "
            "JOIN managed_mv_defs d ON d.id = r.mv_id WHERE r.physical_table IS NOT NULL"
        )
        for r in rows:
            out.add(make_fqn(r["catalog"], r["schema_name"], r["physical_table"]))
        return sorted(out)


# ------------------------------------------------------------------ adopt registry.json
async def adopt_entries(ctx: Any, entries: list[dict[str, Any]], user: str | None = None) -> dict[str, Any]:
    """Adopt `kind: mv` registry entries that already exist as `<name>__v1` + view."""
    adopted: list[str] = []
    skipped: list[dict[str, str]] = []
    for e in entries:
        if e.get("kind") != "mv":
            continue
        try:
            parts = str(e["fqn"]).split(".")
            if len(parts) != 3:
                raise MvError(f"bad fqn {e.get('fqn')!r}")
            if await get_def(ctx.db, ".".join(parts)) is not None:
                skipped.append({"fqn": e["fqn"], "reason": "already managed"})
                continue
            spec = {
                "catalog": parts[0], "schema_name": parts[1], "name": parts[2], "definition_sql": e["sql"],
                "description": e.get("description"), "owner": e.get("owner") or user, "team": e.get("team"),
                "refresh_mode": "replace", "live_version": 1, "refresh_cron": e.get("refresh_cron"),
            }
            d = await create_mv(ctx, spec, created_by=user)
            if e.get("depends_on"):
                deps = [str(x).lower() for x in e["depends_on"]]
                await ctx.db.execute(
                    "UPDATE managed_mv_defs SET depends_on = %s WHERE id = %s", deps, d["id"])
                d["depends_on"] = deps
            heads = await _heads(ctx, d["depends_on"]) if ctx.trino is not None else {}
            await ctx.db.execute(
                "INSERT INTO managed_mv_refreshes (mv_id, state, finished_at, physical_table, source_snapshots) "
                "VALUES (%s, 'succeeded', now(), %s, %s)",
                d["id"], physical_name(d, 1), Jsonb({k: v for k, v in heads.items() if v is not None}),
            )
            if ctx.trino is not None:
                try:
                    await _stamp_comment(ctx, d, {"user": d.get("owner"), "source": SOURCE})
                except Exception:
                    log.warning("adopt: COMMENT ON VIEW %s failed", d["fqn"], exc_info=True)
            await _register_kinds(ctx, d)
            adopted.append(d["fqn"])
        except (MvError, Conflict, KeyError) as ex:
            skipped.append({"fqn": str(e.get("fqn")), "reason": str(ex)})
    return {"adopted": adopted, "skipped": skipped}
