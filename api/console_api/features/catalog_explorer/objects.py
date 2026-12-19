"""Schema browser read model: the tables of one schema joined with governance, usage and health metadata.

Every join is optional and degrades to "unknown" (reported in `sources`): a missing feature's table, or no database at
all, never breaks the listing. Tables of a schema come from Trino (the caller's view); everything else is Postgres.
Sorting, filtering and paging happen here, over the whole schema, so the UI can page 1000+ objects.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

log = logging.getLogger("console.catalog_explorer")

TAG_KEYS = ("certified", "tier", "contains_pii", "domain", "sensitivity")
NEGATIVE = {"", "false", "no", "0", "off", "public", "none"}
SORTS = (
    "name", "type", "owner", "team", "tier", "certified", "pii", "domain", "reads_30d", "reads_7d", "heat",
    "last_updated", "last_read", "health",
)
HEAT_ORDER = {"hot": 0, "warm": 1, "cool": 2, "cold": 3, "dormant": 4}
TIER_ORDER = {"gold": 0, "silver": 1, "bronze": 2, "tier1": 0, "tier2": 1, "tier3": 2}


def truthy(v: Any) -> bool:
    return v is not None and str(v).strip().lower() not in NEGATIVE


async def _safe(db: Any, sources: dict[str, bool], name: str, sql: str, *args: Any) -> list[dict[str, Any]]:
    if db is None:
        sources[name] = False
        return []
    try:
        rows = await db.fetch(sql, *args)
        sources[name] = True
        return list(rows)
    except Exception as e:  # an optional feature's table may not exist
        log.info("catalog_explorer: optional source %s unavailable (%s)", name, str(e).splitlines()[0] if str(e) else e)
        sources[name] = False
        return []


def _ts(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=UTC)
    return None


async def enrich(db: Any, catalog: str, schema: str, tables: list[dict[str, Any]]
                 ) -> tuple[list[dict[str, Any]], dict[str, bool]]:
    """Rows `{name, type, fqn, owner, team, certified, tier, pii, domain, sensitivity, reads_7d, reads_30d, heat,
    last_read, last_updated, health, health_flags}` for each table of `catalog.schema`."""
    sources: dict[str, bool] = {}
    cat, sch = catalog.lower(), f"{catalog}.{schema}".lower()
    prefix = sch + "."
    scope = [cat, sch]
    like = len(prefix)

    contacts = {r["fqn"]: r for r in await _safe(
        db, sources, "gov_tags_contacts",
        "SELECT fqn, owner, team FROM gov_tags_contacts WHERE fqn = ANY(%s) OR left(fqn, %s) = %s",
        scope, like, prefix)}
    tags: dict[str, dict[str, str]] = {}
    for r in await _safe(
        db, sources, "gov_tags_tags",
        "SELECT fqn, key, value FROM gov_tags_tags WHERE key = ANY(%s) AND level <> 'column' "
        "AND (fqn = ANY(%s) OR left(fqn, %s) = %s)",
        list(TAG_KEYS), scope, like, prefix,
    ):
        tags.setdefault(r["fqn"], {})[r["key"]] = r["value"]

    heat_rows = {r["fqn"]: r for r in await _safe(
        db, sources, "dataset_heat",
        "SELECT fqn, COALESCE(sum(reads) FILTER (WHERE day > current_date - 7), 0)::bigint AS reads_7d, "
        "COALESCE(sum(reads) FILTER (WHERE day > current_date - 30), 0)::bigint AS reads_30d, "
        "max(last_read_at) AS last_read_at, max(last_write_at) AS last_write_at "
        "FROM dataset_heat_daily WHERE left(fqn, %s) = %s GROUP BY fqn",
        like, prefix)}
    history_days = 0.0
    cfg: dict[str, Any] | None = None
    if sources.get("dataset_heat"):
        try:
            from console_api.features.dataset_heat import config as heat_cfg  # optional feature

            cfg = await heat_cfg.load(db)
            min_day = await db.fetchval("SELECT min(day) FROM dataset_heat_daily")
            if min_day is not None:
                history_days = float((datetime.now(UTC).date() - min_day).days + 1)
        except Exception as e:
            log.info("catalog_explorer: heat thresholds unavailable (%s)", e)
            cfg = None
    fresh = {r["fqn"]: r["last_data_change_at"] for r in await _safe(
        db, sources, "freshness",
        "SELECT lower(catalog || '.' || schema_name || '.' || table_name) AS fqn, last_data_change_at "
        "FROM freshness_tables WHERE NOT dropped AND lower(catalog) = %s AND lower(schema_name) = %s",
        cat, schema.lower())}
    health = {r["fqn"]: r for r in await _safe(
        db, sources, "health_score",
        "SELECT fqn, score, flags FROM health_score_latest WHERE left(fqn, %s) = %s", like, prefix)}

    now = datetime.now(UTC)
    out: list[dict[str, Any]] = []
    for t in tables:
        fqn = f"{sch}.{t['name']}".lower()
        owner = team = None
        eff: dict[str, str] = {}
        for anc in (fqn, sch, cat):  # closest ancestor wins, per field
            c = contacts.get(anc)
            if c:
                owner = owner or c.get("owner")
                team = team or c.get("team")
            for k, v in tags.get(anc, {}).items():
                eff.setdefault(k, v)
        h = heat_rows.get(fqn) or {}
        r7, r30 = int(h.get("reads_7d") or 0), int(h.get("reads_30d") or 0)
        last_read = _ts(h.get("last_read_at"))
        heat = None
        if cfg is not None:
            from console_api.features.dataset_heat.rating import days_since, rate

            heat = rate(r7, r30, days_since(last_read, now), history_days, cfg)[0]
        updated = [x for x in (_ts(h.get("last_write_at")), _ts(fresh.get(fqn))) if x is not None]
        hs = health.get(fqn)
        out.append({
            "name": t["name"], "type": t["type"], "fqn": fqn,
            "owner": owner, "team": team,
            "certified": truthy(eff.get("certified")), "tier": eff.get("tier"),
            "pii": truthy(eff.get("contains_pii")), "domain": eff.get("domain"), "sensitivity": eff.get("sensitivity"),
            "reads_7d": r7, "reads_30d": r30, "heat": heat,
            "last_read": last_read.isoformat() if last_read else None,
            "last_updated": max(updated).isoformat() if updated else None,
            "health": round(float(hs["score"])) if hs and hs.get("score") is not None else None,
            "health_flags": list(hs.get("flags") or []) if hs else [],
        })
    return out, sources


def filter_rows(rows: list[dict[str, Any]], *, q: str | None = None, kind: str | None = None,
                certified: bool | None = None, pii: bool | None = None, tier: str | None = None,
                heat: str | None = None, owner: str | None = None) -> list[dict[str, Any]]:
    ql = q.lower() if q else None
    out = []
    for r in rows:
        hay = f"{r['name']} {r['owner'] or ''} {r['domain'] or ''}".lower()
        if ql and ql not in hay:
            continue
        if kind and r["type"] != kind.upper():
            continue
        if certified is not None and r["certified"] != certified:
            continue
        if pii is not None and r["pii"] != pii:
            continue
        if tier and (r["tier"] or "").lower() != tier.lower():
            continue
        if heat and r["heat"] != heat:
            continue
        if owner and (r["owner"] or "").lower() != owner.lower():
            continue
        out.append(r)
    return out


def _key(r: dict[str, Any], sort: str) -> Any:
    """Comparable value (None sorts last); text compares case-insensitively."""
    if sort == "name":
        return r["name"].lower()
    if sort == "type":
        return r["type"]
    if sort in ("owner", "team", "domain"):
        v = r[sort]
        return v.lower() if v else None
    if sort == "tier":
        v = r["tier"]
        return None if v is None else (TIER_ORDER.get(v.lower(), 50), v.lower())
    if sort == "certified":
        return 0 if r["certified"] else 1
    if sort == "pii":
        return 0 if r["pii"] else 1
    if sort == "heat":
        return HEAT_ORDER.get(r["heat"]) if r["heat"] else None
    return r.get({"last_read": "last_read", "last_updated": "last_updated"}.get(sort, sort))


def sort_rows(rows: list[dict[str, Any]], sort: str, order: str) -> list[dict[str, Any]]:
    """Stable sort by `sort` then name; objects with no value always come last, in either direction."""
    rows = sorted(rows, key=lambda r: r["name"].lower())
    have = [r for r in rows if _key(r, sort) is not None]
    none = [r for r in rows if _key(r, sort) is None]
    have.sort(key=lambda r: _key(r, sort), reverse=order == "desc")
    return have + none


def facets(rows: list[dict[str, Any]]) -> dict[str, Any]:
    tiers: dict[str, int] = {}
    for r in rows:
        if r["tier"]:
            tiers[r["tier"]] = tiers.get(r["tier"], 0) + 1
    return {
        "certified": sum(1 for r in rows if r["certified"]),
        "pii": sum(1 for r in rows if r["pii"]),
        "tiers": tiers,
        "heat": {h: sum(1 for r in rows if r["heat"] == h) for h in HEAT_ORDER if any(r["heat"] == h for r in rows)},
    }
