"""dataset_heat read model and actions.

build_rows() joins the rollup (dataset_heat_daily) with the inventory and, when installed, storage_growth, lineage,
managed_mv, import_dbt, gov_tags, freshness. Every optional source degrades to "unknown" and is reported in
`meta.sources`, so the page works with any subset of features.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import UTC, date, datetime
from typing import Any

from console_api.core.sqlsafe import qualified

from . import config as cfgmod
from .exclusion import is_excluded
from .rating import RATINGS, days_since, effective_idle_days, rate

log = logging.getLogger("console.dataset_heat")
FEATURE_ID = "dataset_heat"
GB = 1024.0**3
NEGATIVE = {"", "false", "no", "0", "off"}
GOV_TAG_KEYS = ("tier", "lifecycle", "certified", "deprecated_on", "drop_planned_for")
HEAT_ORDER = {r: i for i, r in enumerate(RATINGS)}
LIFECYCLE_TAGS = ("lifecycle", "deprecated_on", "deprecated_reason", "drop_planned_for")

AGG_SQL = """
SELECT fqn,
  COALESCE(sum(reads) FILTER (WHERE day > current_date - 7), 0)::bigint AS reads_7d,
  COALESCE(sum(reads) FILTER (WHERE day > current_date - 30), 0)::bigint AS reads_30d,
  COALESCE(sum(reads) FILTER (WHERE day > current_date - 90), 0)::bigint AS reads_90d,
  COALESCE(sum(reads), 0)::bigint AS reads_all,
  COALESCE(sum(writes) FILTER (WHERE day > current_date - 30), 0)::bigint AS writes_30d,
  (count(DISTINCT user_name) FILTER (WHERE reads > 0 AND day > current_date - 30))::int AS users_30d,
  (count(DISTINCT user_name) FILTER (WHERE reads > 0 AND day > current_date - 90))::int AS users_90d,
  (count(DISTINCT tool) FILTER (WHERE reads > 0 AND day > current_date - 30))::int AS tools_30d,
  (count(DISTINCT tool) FILTER (WHERE reads > 0 AND day > current_date - 90))::int AS tools_90d,
  array_remove(array_agg(DISTINCT tool) FILTER (WHERE reads > 0 AND day > current_date - 90), NULL) AS tools,
  array_remove(array_agg(DISTINCT tool) FILTER (WHERE reads > 0 AND day > current_date - 30), NULL) AS tools_recent,
  array_remove(array_agg(DISTINCT tool) FILTER (WHERE writes > 0), NULL) AS writer_tools,
  max(last_read_at) AS last_read_at, max(last_write_at) AS last_write_at
FROM dataset_heat_daily GROUP BY fqn
"""


def ancestors_of(fqn: str) -> list[str]:
    p = fqn.split(".")
    return [".".join(p[:i]) for i in range(len(p), 0, -1)]


def _truthy(v: Any) -> bool:
    return str(v).strip().lower() not in NEGATIVE


async def _safe(ctx: Any, sources: dict[str, bool], name: str, sql: str, *args: Any) -> list[dict[str, Any]]:
    try:
        rows = await ctx.db.fetch(sql, *args)
        sources[name] = True
        return rows
    except Exception as e:  # a missing optional feature's table must never break the page
        log.info("dataset_heat: optional source %s unavailable (%s)", name, str(e).splitlines()[0] if str(e) else e)
        sources[name] = False
        return []


# ------------------------------------------------------------------------------------------ read model
async def build_rows(ctx: Any, cfg: dict[str, Any], now: datetime | None = None
                     ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    now = now or datetime.now(UTC)
    sources: dict[str, bool] = {}
    agg = {r["fqn"]: r for r in await ctx.db.fetch(AGG_SQL) if not is_excluded(r["fqn"])}
    objs = [o for o in await ctx.db.fetch("SELECT fqn, catalog, schema_name, name, kind, connector, present, "
                                          "first_seen FROM dataset_heat_objects") if not is_excluded(o["fqn"])]
    min_day = await ctx.db.fetchval("SELECT min(day) FROM dataset_heat_daily")
    history_days = float((now.date() - min_day).days + 1) if isinstance(min_day, date) else 0.0

    storage = {f"{r['catalog']}.{r['schema_name']}.{r['table_name']}".lower(): r for r in await _safe(
        ctx, sources, "storage_growth",
        "SELECT catalog, schema_name, table_name, total_bytes, record_count, file_count FROM storage_growth_latest")}
    mvs = {f"{r['catalog']}.{r['schema_name']}.{r['name']}".lower(): r for r in await _safe(
        ctx, sources, "managed_mv",
        "SELECT catalog, schema_name, name, live_version, owner, team, depends_on FROM managed_mv_defs")}
    dbt_fqns = {str(r["fqn"]).lower() for r in await _safe(
        ctx, sources, "import_dbt",
        "SELECT m->>'fqn' AS fqn FROM import_dbt_batches b, jsonb_array_elements(b.created->'mvs') m "
        "WHERE b.state = 'applied'") if r.get("fqn")}
    edges = await _safe(ctx, sources, "lineage", "SELECT src, dst FROM lineage_edges WHERE NOT stale")
    fresh = {f"{r['catalog']}.{r['schema_name']}.{r['table_name']}".lower(): r["last_data_change_at"]
             for r in await _safe(ctx, sources, "freshness",
                                  "SELECT catalog, schema_name, table_name, last_data_change_at "
                                  "FROM freshness_tables WHERE NOT dropped")}
    contacts = {r["fqn"]: r for r in await _safe(ctx, sources, "gov_tags",
                                                  "SELECT fqn, owner, team FROM gov_tags_contacts")}
    tag_keys = sorted(set(cfg["keep_tags"]) | set(GOV_TAG_KEYS))
    tags: dict[str, dict[str, str]] = defaultdict(dict)
    for r in await _safe(ctx, sources, "gov_tags_tags",
                         "SELECT fqn, key, value FROM gov_tags_tags WHERE key = ANY(%s)", tag_keys):
        tags[r["fqn"]][r["key"]] = r["value"]

    dependents: dict[str, list[str]] = defaultdict(list)
    for e in edges:
        if e["dst"] not in dependents[e["src"]]:
            dependents[e["src"]].append(e["dst"])
    for mv_fqn, d in mvs.items():
        for dep in d.get("depends_on") or []:
            dep = str(dep).lower()
            if mv_fqn not in dependents[dep]:
                dependents[dep].append(mv_fqn)

    inventoried = {o["catalog"] for o in objs}
    present = {o["fqn"]: o for o in objs if o["present"]}
    skip = set(cfg["exclude_catalogs"])
    pipeline = set(cfg["pipeline_tools"])
    fed_cats = set(cfg["federated_catalogs"])
    lake = set(cfg["lake_connectors"])

    fqns = set(present)
    for f in agg:
        cat = f.split(".", 1)[0]
        if cat in skip:
            continue
        if cat in inventoried and f not in present:
            continue  # inventoried catalog, object gone (dropped) or never listed
        fqns.add(f)

    rows: list[dict[str, Any]] = []
    for f in sorted(fqns):
        catalog, schema, name = f.split(".", 2)
        o = present.get(f)
        a = agg.get(f) or {}
        mv = mvs.get(f)
        last_read = a.get("last_read_at")
        last_write = max([t for t in (a.get("last_write_at"), fresh.get(f)) if t is not None], default=None)
        idle = days_since(last_read, now)
        r7, r30 = int(a.get("reads_7d") or 0), int(a.get("reads_30d") or 0)
        rating, limited = rate(r7, r30, idle, history_days, cfg)
        connector = o["connector"] if o else None
        kind = "mv" if mv else (o["kind"] if o else "table")
        if f in dbt_fqns or "dbt" in (a.get("writer_tools") or []):
            origin = "dbt"
        elif mv:
            origin = "mv"
        elif catalog in fed_cats or (connector and connector not in lake):
            origin = "federated"
        else:
            origin = "native"
        st = storage.get(f)
        if mv and mv.get("live_version"):
            st = storage.get(f"{f}__v{int(mv['live_version'])}", st)
        size: int | None = int(st["total_bytes"]) if st else (0 if kind == "view" else None)
        eff: dict[str, Any] = {}
        owner = team = None
        for anc in ancestors_of(f):
            c = contacts.get(anc)
            if c:
                owner = owner or c.get("owner")
                team = team or c.get("team")
            for k, v in tags.get(anc, {}).items():
                eff.setdefault(k, v)
        if mv:
            owner, team = mv.get("owner") or owner, mv.get("team") or team
        recent = a.get("tools_recent") or []
        keep = any(_truthy(eff[k]) for k in cfg["keep_tags"] if k in eff) or \
            str(eff.get("tier", "")).lower() in cfg["keep_tier_values"]
        lifecycle = str(eff.get("lifecycle", "")).lower()
        status = "keep" if keep else (lifecycle if lifecycle in ("deprecated", "scheduled_drop") else None)
        rows.append({
            "fqn": f, "catalog": catalog, "schema": schema, "name": name, "kind": kind, "origin": origin,
            "rating": rating, "history_limited": limited,
            "reads_7d": r7, "reads_30d": r30, "reads_90d": int(a.get("reads_90d") or 0),
            "users_30d": int(a.get("users_30d") or 0), "users_90d": int(a.get("users_90d") or 0),
            "tools_30d": int(a.get("tools_30d") or 0), "tools_90d": int(a.get("tools_90d") or 0),
            "tools": list(a.get("tools") or []), "writer_tools": list(a.get("writer_tools") or []),
            "writes_30d": int(a.get("writes_30d") or 0),
            "pipeline_only": bool(recent) and all(t in pipeline for t in recent),
            "last_read_at": last_read, "last_write_at": last_write,
            "idle_days": None if idle is None else round(idle, 1), "never_read": last_read is None,
            "storage_bytes": size, "record_count": int(st["record_count"]) if st else None,
            "owner": owner, "team": team, "keep": keep, "certified": _truthy(eff.get("certified", "false")),
            "tier": eff.get("tier"), "status": status,
            "dependents": dependents.get(f, []),
            "first_seen": o["first_seen"] if o else None,
        })
    meta = {"history_days": history_days, "sources": sources, "generated_at": now, "inventory_objects": len(present),
            "config": cfg}
    return rows, meta


def eff_idle(row: dict[str, Any], meta: dict[str, Any]) -> float:
    return effective_idle_days(row["idle_days"], float(meta["history_days"]))


# ------------------------------------------------------------------------------------------ views
def overview(rows: list[dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    counts = dict.fromkeys(RATINGS, 0)
    bytes_by = dict.fromkeys(RATINGS, 0)
    by_schema: dict[tuple[str, str], dict[str, Any]] = {}
    kinds: dict[str, int] = defaultdict(int)
    origins: dict[str, int] = defaultdict(int)
    for r in rows:
        counts[r["rating"]] += 1
        bytes_by[r["rating"]] += r["storage_bytes"] or 0
        kinds[r["kind"]] += 1
        origins[r["origin"]] += 1
        s = by_schema.setdefault((r["catalog"], r["schema"]), {
            "catalog": r["catalog"], "schema": r["schema"], "total": 0, "bytes": 0,
            "counts": dict.fromkeys(RATINGS, 0), "cells": []})
        s["total"] += 1
        s["bytes"] += r["storage_bytes"] or 0
        s["counts"][r["rating"]] += 1
        s["cells"].append({"fqn": r["fqn"], "name": r["name"], "rating": r["rating"], "reads_30d": r["reads_30d"]})
    schemas = sorted(by_schema.values(), key=lambda s: (-(s["counts"]["hot"] + s["counts"]["warm"]), s["schema"]))
    for s in schemas:
        s["cells"].sort(key=lambda c: (HEAT_ORDER[c["rating"]], -c["reads_30d"], c["name"]))
    hot = sorted((r for r in rows if r["rating"] == "hot"), key=lambda r: -r["reads_7d"])[:10]
    return {
        "total": len(rows), "counts": counts, "bytes": bytes_by, "total_bytes": sum(bytes_by.values()),
        "kinds": dict(kinds), "origins": dict(origins), "by_schema": schemas,
        "top_hot": [{k: r[k] for k in ("fqn", "reads_7d", "users_30d", "tools_30d", "owner")} for r in hot],
        "history_days": meta["history_days"], "sources": meta["sources"], "generated_at": meta["generated_at"],
        "thresholds": {k: meta["config"][k] for k in ("hot_reads_7d", "warm_reads_30d", "cool_days", "cold_days")},
    }


SORTS = {
    "name": lambda r: r["fqn"],
    "reads_30d": lambda r: r["reads_30d"],
    "reads_7d": lambda r: r["reads_7d"],
    "reads_90d": lambda r: r["reads_90d"],
    "size": lambda r: r["storage_bytes"] or 0,
    "idle": lambda r: (10**9 if r["idle_days"] is None else r["idle_days"]),
    "rating": lambda r: HEAT_ORDER[r["rating"]],
    "users": lambda r: r["users_30d"],
}


def filter_rows(rows: list[dict[str, Any]], meta: dict[str, Any], *, rating: str | None = None,
                schema: str | None = None, catalog: str | None = None, kind: str | None = None,
                origin: str | None = None, owner: str | None = None, q: str | None = None,
                min_idle_days: float | None = None) -> list[dict[str, Any]]:
    ratings = {x.strip().lower() for x in (rating or "").split(",") if x.strip()}
    out = []
    for r in rows:
        if ratings and r["rating"] not in ratings:
            continue
        if schema and r["schema"] != schema.lower():
            continue
        if catalog and r["catalog"] != catalog.lower():
            continue
        if kind and r["kind"] != kind:
            continue
        if origin and r["origin"] != origin:
            continue
        if owner and owner.lower() not in f"{r['owner'] or ''} {r['team'] or ''}".lower():
            continue
        if q and q.lower() not in r["fqn"]:
            continue
        if min_idle_days is not None and eff_idle(r, meta) < min_idle_days:
            continue
        out.append(r)
    return out


def sort_rows(rows: list[dict[str, Any]], sort: str, order: str) -> list[dict[str, Any]]:
    key = SORTS.get(sort, SORTS["reads_30d"])
    return sorted(rows, key=lambda r: (key(r), r["fqn"]), reverse=order != "asc")


# ------------------------------------------------------------------------------------------ cleanup
def _blocker(kind: str, severity: str, message: str, **detail: Any) -> dict[str, Any]:
    return {"kind": kind, "severity": severity, "message": message, **detail}


def compute_blockers(row: dict[str, Any], by_fqn: dict[str, dict[str, Any]], meta: dict[str, Any],
                     cfg: dict[str, Any], idle_days: float, consumers: list[str], now: datetime
                     ) -> list[dict[str, Any]]:
    """Safety check for dropping `row`. `hard` blockers stop 'schedule drop'; `soft` ones are warnings."""
    out: list[dict[str, Any]] = []
    live: list[str] = []
    idle: list[str] = []
    for d in row["dependents"]:
        dr = by_fqn.get(d)
        (idle if dr is not None and eff_idle(dr, meta) >= idle_days else live).append(d)
    if live:
        out.append(_blocker("dependents", "hard", f"{len(live)} live downstream dependent(s): " + ", ".join(live[:3])
                            + ("..." if len(live) > 3 else ""), objects=live))
    mv_live = [d for d in live if by_fqn.get(d, {}).get("kind") == "mv"]
    if mv_live:
        out.append(_blocker("feeds_mv", "hard", "feeds managed MV " + ", ".join(mv_live[:3]), objects=mv_live))
    if idle:
        out.append(_blocker("dependents_idle", "soft",
                            f"{len(idle)} downstream dependent(s) are also idle; drop them together", objects=idle))
    lw = days_since(row["last_write_at"], now)
    if lw is not None and lw < cfg["write_grace_days"]:
        out.append(_blocker("written_recently", "hard",
                            f"written {lw:.1f} days ago (grace {cfg['write_grace_days']}d)", days=round(lw, 1)))
    if consumers:
        out.append(_blocker("registered_consumer", "hard", "read by registered consumer " + ", ".join(consumers[:3]),
                            consumers=consumers))
    if row["keep"]:
        out.append(_blocker("keep_tag", "hard", "tagged keep/critical"))
    if row["status"] == "scheduled_drop":
        out.append(_blocker("drop_scheduled", "soft", "a drop is already scheduled"))
    if row["certified"]:
        out.append(_blocker("certified", "soft", "tagged certified"))
    if row["pipeline_only"]:
        out.append(_blocker("pipeline_reads", "soft", "only read by pipelines (" + ", ".join(row["tools"][:3]) + ")"))
    return out


def safety(blockers: list[dict[str, Any]]) -> tuple[bool, int]:
    hard = any(b["severity"] == "hard" for b in blockers)
    return (not hard), sum(1 for b in blockers if b["severity"] == "soft")


async def consumer_matches(ctx: Any, fqns: list[str], lookback_days: int) -> dict[str, list[str]]:
    """fqn -> names of registered impact_analysis consumers that read it within the lookback."""
    svc = ctx.registry.service("impact_analysis")
    if svc is None or not fqns:
        return {}
    pairs = await ctx.db.fetch(
        "SELECT fqn, user_name, tool FROM dataset_heat_daily WHERE fqn = ANY(%s) AND reads > 0 "
        "AND day > current_date - %s GROUP BY fqn, user_name, tool", fqns, lookback_days)
    cache: dict[tuple[str, str], list[str]] = {}
    out: dict[str, set[str]] = defaultdict(set)
    for p in pairs:
        key = (p["user_name"], p["tool"])
        if key not in cache:
            try:
                cache[key] = [c["name"] for c in await svc.match_consumers(key[0], key[1], [])]
            except Exception:
                log.exception("impact_analysis.match_consumers failed")
                cache[key] = []
        out[p["fqn"]].update(cache[key])
    return {f: sorted(v) for f, v in out.items()}


async def refresh_costs(ctx: Any, fqns: list[str]) -> dict[str, float]:
    """30-day compute cost (cost_model rates) of the queries that wrote each object."""
    if not fqns:
        return {}
    try:
        rows = await ctx.db.fetch(
            "SELECT regexp_replace(e.output_table, '__v[0-9]+$', '') AS fqn, sum(c.cost_total_usd) AS usd "
            "FROM query_events e JOIN cost_model_query c ON c.query_id = e.query_id "
            "WHERE e.end_time > now() - interval '30 days' AND NOT e.internal "
            "AND regexp_replace(e.output_table, '__v[0-9]+$', '') = ANY(%s) GROUP BY 1", fqns)
    except Exception:
        return {}
    return {r["fqn"]: float(r["usd"] or 0) for r in rows}


async def currency(ctx: Any) -> str:
    try:
        v = await ctx.db.fetchval("SELECT currency FROM cost_model_pricing ORDER BY effective_from DESC LIMIT 1")
        return str(v or "USD")
    except Exception:
        return "USD"


async def candidates(ctx: Any, rows: list[dict[str, Any]], meta: dict[str, Any], cfg: dict[str, Any], *,
                     idle_days: float | None = None, min_bytes: int = 0, safe_only: bool = False,
                     sort: str = "safe", limit: int = 500, q: str | None = None,
                     schema: str | None = None) -> dict[str, Any]:
    now = meta["generated_at"]
    x = float(cfg["idle_days"] if idle_days is None else idle_days)
    by_fqn = {r["fqn"]: r for r in rows}
    pool = [r for r in rows if eff_idle(r, meta) >= x and (r["storage_bytes"] or 0) >= min_bytes
            and (not q or q.lower() in r["fqn"]) and (not schema or r["schema"] == schema.lower())]
    consumers = await consumer_matches(ctx, [r["fqn"] for r in pool], int(cfg["consumer_lookback_days"]))
    costs = await refresh_costs(ctx, [r["fqn"] for r in pool])
    cur = await currency(ctx)
    rate_gb = float(cfg["storage_usd_per_gb_month"])
    items = []
    for r in pool:
        bl = compute_blockers(r, by_fqn, meta, cfg, x, consumers.get(r["fqn"], []), now)
        safe, soft = safety(bl)
        size = r["storage_bytes"] or 0
        items.append({
            **r, "idle_days_effective": round(eff_idle(r, meta), 1), "blockers": bl, "safe": safe,
            "soft_warnings": soft, "storage_usd_month": round(size / GB * rate_gb, 4),
            "refresh_usd_30d": round(costs.get(r["fqn"], 0.0), 4),
        })
    if safe_only:
        items = [i for i in items if i["safe"]]
    if sort == "safe":
        items.sort(key=lambda i: (0 if i["safe"] and not i["soft_warnings"] else 1 if i["safe"] else 2,
                                  -(i["storage_bytes"] or 0), -i["idle_days_effective"], i["fqn"]))
    else:
        keys = {"bytes": lambda i: -(i["storage_bytes"] or 0), "idle": lambda i: -i["idle_days_effective"],
                "cost": lambda i: -(i["storage_usd_month"] + i["refresh_usd_30d"]), "name": lambda i: i["fqn"]}
        items.sort(key=lambda i: (keys.get(sort, keys["bytes"])(i), i["fqn"]))
    safe_items = [i for i in items if i["safe"]]
    warn = None
    if meta["history_days"] < x:
        warn = (f"usage history covers {meta['history_days']:.0f} days, less than the {x:.0f}-day idle window: "
                "never-read objects cannot be proven idle yet")
    summary = {
        "idle_days": x, "candidates": len(items), "safe": len(safe_items), "blocked": len(items) - len(safe_items),
        "reclaim_bytes": sum(i["storage_bytes"] or 0 for i in safe_items),
        "reclaim_usd_month": round(sum(i["storage_usd_month"] for i in safe_items), 4),
        "all_bytes": sum(i["storage_bytes"] or 0 for i in items),
        "refresh_usd_30d": round(sum(i["refresh_usd_30d"] for i in items), 4),
        "currency": cur, "storage_usd_per_gb_month": rate_gb, "history_days": meta["history_days"],
        "history_warning": warn,
    }
    return {"items": items[:limit], "total": len(items), "summary": summary}


# ------------------------------------------------------------------------------------------ detail
async def detail(ctx: Any, fqn: str, rows: list[dict[str, Any]], meta: dict[str, Any], cfg: dict[str, Any]
                 ) -> dict[str, Any] | None:
    by_fqn = {r["fqn"]: r for r in rows}
    row = by_fqn.get(fqn)
    if row is None:
        return None
    x = float(cfg["idle_days"])
    cons = await consumer_matches(ctx, [fqn], int(cfg["consumer_lookback_days"]))
    bl = compute_blockers(row, by_fqn, meta, cfg, x, cons.get(fqn, []), meta["generated_at"])
    series = await ctx.db.fetch(
        "SELECT day, sum(reads)::int AS reads, sum(writes)::int AS writes FROM dataset_heat_daily "
        "WHERE fqn = %s AND day > current_date - 90 GROUP BY day ORDER BY day", fqn)
    users = await ctx.db.fetch(
        "SELECT user_name, sum(reads)::int AS reads, max(last_read_at) AS last_read_at FROM dataset_heat_daily "
        "WHERE fqn = %s AND reads > 0 AND day > current_date - 90 GROUP BY user_name ORDER BY 2 DESC LIMIT 15", fqn)
    tools = await ctx.db.fetch(
        "SELECT tool, sum(reads)::int AS reads, sum(writes)::int AS writes FROM dataset_heat_daily "
        "WHERE fqn = %s AND day > current_date - 90 GROUP BY tool ORDER BY 2 DESC, 3 DESC LIMIT 15", fqn)
    actions = await ctx.db.fetch(
        "SELECT action, actor, detail, created_at FROM dataset_heat_actions WHERE fqn = %s "
        "ORDER BY created_at DESC LIMIT 10", fqn)
    deps = []
    for d in row["dependents"]:
        dr = by_fqn.get(d)
        deps.append({"fqn": d, "rating": dr["rating"] if dr else None, "kind": dr["kind"] if dr else None,
                     "reads_30d": dr["reads_30d"] if dr else None})
    safe, soft = safety(bl)
    return {**row, "blockers": bl, "safe": safe, "soft_warnings": soft, "series": series, "top_users": users,
            "top_tools": tools, "actions": actions, "dependents_detail": deps}


# ------------------------------------------------------------------------------------------ actions
ACTIONS = ("deprecate", "undeprecate", "keep", "notify", "schedule_drop")


def drop_item(r: dict[str, Any]) -> dict[str, Any]:
    if r["kind"] == "mv":
        return {"type": "drop_mv", "fqn": r["fqn"], "sql": None}
    verb = "VIEW" if r["kind"] == "view" else "TABLE"
    return {"type": f"drop_{verb.lower()}", "fqn": r["fqn"],
            "sql": f"DROP {verb} {qualified(r['catalog'], r['schema'], r['name'])}"}


async def _log_action(ctx: Any, fqn: str, action: str, actor: str, detail: dict[str, Any]) -> None:
    from psycopg.types.json import Jsonb

    await ctx.db.execute("INSERT INTO dataset_heat_actions (fqn, action, actor, detail) VALUES (%s, %s, %s, %s)",
                         fqn, action, actor, Jsonb(detail))


async def create_release(ctx: Any, *, title: str, description: str, planned_for: date, items: list[dict[str, Any]],
                         actor: str) -> dict[str, Any] | None:
    """Optional `releases` feature. Contract: registry service `releases` exposing
    `async create_planned(*, title, description, planned_for, items, created_by) -> dict` (with an `id`).
    Returns None when the service (or the method) is absent: the caller then only tags."""
    svc = ctx.registry.service("releases")
    fn = getattr(svc, "create_planned", None) if svc is not None else None
    if fn is None:
        return None
    res = await fn(title=title, description=description, planned_for=planned_for, items=items, created_by=actor)
    return res if isinstance(res, dict) else {"id": res}


async def act(ctx: Any, action: str, fqns: list[str], actor: str, *, rows: list[dict[str, Any]],
              meta: dict[str, Any], cfg: dict[str, Any], note: str | None = None, planned_for: date | None = None,
              force: bool = False) -> dict[str, Any]:
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    by_fqn = {r["fqn"]: r for r in rows}
    today = datetime.now(UTC).date().isoformat()
    gov = ctx.registry.service("gov_tags")
    results: list[dict[str, Any]] = []

    def fail(f: str, msg: str, **kw: Any) -> None:
        results.append({"fqn": f, "ok": False, "error": msg, **kw})

    if action != "notify" and gov is None:
        return {"action": action, "release": None, "mode": None,
                "results": [{"fqn": f, "ok": False, "error": "gov_tags feature is not installed"} for f in fqns]}

    if action == "notify":
        notify = ctx.registry.service("notify")
        for f in fqns:
            r = by_fqn.get(f)
            if r is None:
                fail(f, "unknown object")
                continue
            if notify is None:
                fail(f, "notify feature is not installed")
                continue
            idle = "never read" if r["never_read"] else f"last read {r['idle_days']:.0f} days ago"
            ids = await notify.send(
                kind="dataset_heat.cleanup", title=f"Cleanup candidate: {f}",
                body=f"{f} ({r['kind']}) has had no recent reads ({idle}, {r['reads_90d']} reads in 90 days). "
                     f"Tag it `keep` if it should stay. {note or ''}".strip(),
                severity="info", fqn=f, link="/observability/heat?tab=cleanup", dedup_key=f"dataset_heat:{f}")
            await _log_action(ctx, f, "notify", actor, {"outbox_ids": ids, "owner": r["owner"]})
            results.append({"fqn": f, "ok": True, "owner": r["owner"], "queued": len(ids or [])})
        return {"action": action, "results": results, "release": None, "mode": None}

    if action == "schedule_drop":
        if planned_for is None or planned_for < datetime.now(UTC).date():
            raise ValueError("planned_for must be today or later")
        x = float(cfg["idle_days"])
        cons = await consumer_matches(ctx, [f for f in fqns if f in by_fqn], int(cfg["consumer_lookback_days"]))
        ok_rows: list[dict[str, Any]] = []
        for f in fqns:
            r = by_fqn.get(f)
            if r is None:
                fail(f, "unknown object")
                continue
            bl = compute_blockers(r, by_fqn, meta, cfg, x, cons.get(f, []), meta["generated_at"])
            hard = [b for b in bl if b["severity"] == "hard"]
            if hard and not force:
                fail(f, "blocked: " + "; ".join(b["message"] for b in hard), blockers=hard)
                continue
            ok_rows.append(r)
        release: dict[str, Any] | None = None
        mode = None
        if ok_rows:
            try:
                release = await create_release(
                    ctx, title=f"Drop {len(ok_rows)} idle dataset(s)",
                    description=note or (f"Cleanup from dataset heat: no reads in {x:.0f}+ days. "
                                         "Owners were notified; tag `keep` to cancel."),
                    planned_for=planned_for, items=[drop_item(r) for r in ok_rows], actor=actor)
            except Exception as e:
                log.exception("releases.create_planned failed")
                for r in ok_rows:
                    fail(r["fqn"], f"could not create the planned release: {e}")
                return {"action": action, "results": results, "release": None, "mode": None}
            mode = "release" if release else "tag_only"
            for r in ok_rows:
                f = r["fqn"]
                await gov.set_tag(f, "lifecycle", "scheduled_drop", actor=actor)
                await gov.set_tag(f, "drop_planned_for", planned_for.isoformat(), actor=actor)
                await _log_action(ctx, f, "schedule_drop", actor, {
                    "planned_for": planned_for.isoformat(), "release": (release or {}).get("id"), "mode": mode})
                results.append({"fqn": f, "ok": True, "planned_for": planned_for.isoformat(),
                                "release_id": (release or {}).get("id")})
        return {"action": action, "results": results, "release": release, "mode": mode}

    for f in fqns:
        r = by_fqn.get(f)
        if r is None:
            fail(f, "unknown object")
            continue
        if action == "deprecate":
            idle = r["idle_days"] if r["idle_days"] is not None else meta["history_days"]
            await gov.set_tag(f, "lifecycle", "deprecated", actor=actor)
            await gov.set_tag(f, "deprecated_on", today, actor=actor)
            await gov.set_tag(f, "deprecated_reason", note or f"no reads in {idle:.0f} days (dataset heat)",
                              actor=actor)
        elif action == "undeprecate":
            for k in LIFECYCLE_TAGS:
                await gov.delete_tag(f, k, actor=actor)
        else:  # keep
            await gov.set_tag(f, "keep", "true", actor=actor)
            if r["status"] in ("deprecated", "scheduled_drop"):
                for k in LIFECYCLE_TAGS:
                    await gov.delete_tag(f, k, actor=actor)
        await _log_action(ctx, f, action, actor, {"note": note})
        results.append({"fqn": f, "ok": True})
    return {"action": action, "results": results, "release": None, "mode": None}


class HeatService:
    """Registry service `dataset_heat`: one object's rating, for other features."""

    def __init__(self, ctx: Any):
        self.ctx = ctx

    async def rating(self, fqn: str) -> dict[str, Any] | None:
        cfg = await cfgmod.load(self.ctx.db)
        rows, _ = await build_rows(self.ctx, cfg)
        for r in rows:
            if r["fqn"] == fqn.lower():
                return {k: r[k] for k in ("fqn", "rating", "reads_7d", "reads_30d", "reads_90d", "last_read_at",
                                          "idle_days", "storage_bytes")}
        return None


async def startup(ctx: Any) -> None:
    ctx.registry.register("service", FEATURE_ID, HeatService(ctx))
