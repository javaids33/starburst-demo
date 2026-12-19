"""Freshness service: storage, queries and the pure helpers used by the feeders."""

from __future__ import annotations

import inspect
import re
from datetime import UTC, datetime
from typing import Any

from console_api.core import comments
from console_api.core.db import Jsonb

KINDS = ("table", "view", "mv")
DEFAULT_SETTINGS: dict[str, Any] = {"stamp_comments": False, "stamp_schemas": []}
STAMP_MIN_INTERVAL_S = 3600

_ALTER_EXEC_RE = re.compile(r"^\s*ALTER\s+TABLE\s+.+?\s+EXECUTE\b", re.I | re.S)
_COMMENT_RE = re.compile(r"/\*.*?\*/|--[^\n]*", re.S)


def is_maintenance(query_type: str | None, sql: str | None) -> bool:
    """ALTER TABLE .. EXECUTE (optimize, expire_snapshots, ...) rewrites files but changes no data."""
    if (query_type or "").upper() == "ALTER_TABLE_EXECUTE":
        return True
    return bool(sql and _ALTER_EXEC_RE.match(_COMMENT_RE.sub(" ", sql)))


_BACKING_RE = re.compile(r"__v\d+$")
BACKING_SQL_RE = r"__v[0-9]+$"


def is_backing_table(name: str) -> bool:
    """Managed-MV versioned backing tables (<mv>__v4); their freshness belongs to the MV."""
    return bool(_BACKING_RE.search(name or ""))


def split_fqn(fqn: str) -> tuple[str, str, str] | None:
    parts = (fqn or "").split(".")
    if len(parts) != 3 or not all(parts):
        return None
    return parts[0], parts[1], parts[2]


def shape(row: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """DB row -> API item (adds fqn and age_minutes). Pass one `now` per list so equal timestamps get equal ages."""
    ts = row.get("last_data_change_at")
    age = None
    if isinstance(ts, datetime):
        age = max(0.0, ((now or datetime.now(UTC)) - ts).total_seconds() / 60.0)
    return {
        "fqn": f"{row['catalog']}.{row['schema_name']}.{row['table_name']}",
        "catalog": row["catalog"],
        "schema": row["schema_name"],
        "table": row["table_name"],
        "kind": row["kind"],
        "last_data_change_at": ts,
        "age_minutes": age,
        "last_writer": row.get("last_writer"),
        "last_query_id": row.get("last_query_id"),
        "source": row.get("source"),
        "last_snapshot_id": row.get("last_snapshot_id"),
        "last_checked_at": row.get("last_checked_at"),
        "dropped": bool(row.get("dropped")),
        "internal": is_backing_table(row["table_name"]),
    }


_NEWER = (
    "freshness_tables.last_data_change_at IS NULL "
    "OR EXCLUDED.last_data_change_at > freshness_tables.last_data_change_at"
)
_KEEP_MV = "CASE WHEN freshness_tables.kind = 'mv' AND EXCLUDED.kind = 'table' THEN 'mv' ELSE EXCLUDED.kind END"


class FreshnessService:
    def __init__(self, ctx: Any):
        self.ctx = ctx

    # ---- public service contract -------------------------------------------------------------
    async def get(self, fqn: str) -> dict[str, Any] | None:
        parts = split_fqn(fqn)
        if not parts:
            return None
        row = await self.ctx.db.fetchrow(
            "SELECT * FROM freshness_tables WHERE catalog = %s AND schema_name = %s AND table_name = %s", *parts
        )
        if row is None:
            return None
        s = shape(row)
        keys = ("last_data_change_at", "kind", "last_writer", "last_query_id", "source", "last_snapshot_id")
        return {k: s[k] for k in keys}

    async def list(
        self,
        stale_minutes: float | None = None,
        catalog: str | None = None,
        schema: str | None = None,
        include_dropped: bool = False,
        include_internal: bool = True,
        q: str | None = None,
        sort: str = "name",
    ) -> list[dict[str, Any]]:
        where, args = [], []
        if not include_dropped:
            where.append("NOT dropped")
        if catalog:
            where.append("catalog = %s")
            args.append(catalog.lower())
        if schema:
            where.append("schema_name = %s")
            args.append(schema.lower())
        if not include_internal:
            where.append("table_name !~ %s")
            args.append(BACKING_SQL_RE)
        if q and q.strip():
            where.append("(catalog || '.' || schema_name || '.' || table_name) ILIKE %s")
            args.append("%" + re.sub(r"([\\%_])", r"\\\1", q.strip()) + "%")
        if stale_minutes is not None:
            where.append("(last_data_change_at IS NULL OR last_data_change_at < now() - make_interval(secs => %s))")
            args.append(float(stale_minutes) * 60.0)
        sql = "SELECT * FROM freshness_tables"
        if where:
            sql += " WHERE " + " AND ".join(where)
        if sort == "overdue":  # most overdue first: never refreshed, then oldest change
            sql += " ORDER BY last_data_change_at ASC NULLS FIRST, catalog, schema_name, table_name"
        else:
            sql += " ORDER BY catalog, schema_name, table_name"
        now = datetime.now(UTC)
        return [shape(r, now) for r in await self.ctx.db.fetch(sql, *args)]

    async def contacts_for(self, fqns: list[str]) -> dict[str, dict[str, str]]:
        """Effective {owner, team} per fqn (gov_tags inheritance), in one query. Empty when gov_tags is absent."""
        gov = self.ctx.registry.service("gov_tags") if getattr(self.ctx, "registry", None) else None
        if gov is None or not fqns:
            return {}
        from console_api.features.gov_tags.service import ancestors, resolve_effective

        chains = {f: ancestors(f) for f in fqns}
        keys = sorted({a for c in chains.values() for a in c})
        try:
            rows = await self.ctx.db.fetch(
                "SELECT fqn, owner, team, oncall, support_channel FROM gov_tags_contacts WHERE fqn = ANY(%s)", keys
            )
            by = {r["fqn"]: r for r in rows}
            defaults = gov._defaults() if hasattr(gov, "_defaults") else None
            out: dict[str, dict[str, str]] = {}
            for f in fqns:
                eff = resolve_effective(f, by, defaults)
                out[f] = {k: eff[k]["value"] for k in ("owner", "team") if k in eff}
            return out
        except Exception:
            self.ctx.log.warning("freshness contact lookup failed", exc_info=True)
            return {}

    async def list_page(
        self,
        *,
        stale_minutes: float | None = None,
        catalog: str | None = None,
        schema: str | None = None,
        include_dropped: bool = False,
        include_internal: bool = True,
        q: str | None = None,
        sort: str = "name",
        team: str | None = None,
        owner: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Filtered, sorted, paged list; every returned item carries owner and team (effective gov_tags contacts)."""
        rows = await self.list(stale_minutes, catalog, schema, include_dropped, include_internal, q, sort)
        if team or owner:
            con = await self.contacts_for([r["fqn"] for r in rows])
            for r in rows:
                r.update({"owner": con.get(r["fqn"], {}).get("owner"), "team": con.get(r["fqn"], {}).get("team")})
            if team:
                rows = [r for r in rows if (r["team"] or "").lower() == team.strip().lower()]
            if owner:
                rows = [r for r in rows if (r["owner"] or "").lower() == owner.strip().lower()]
        total = len(rows)
        page = rows[offset : offset + limit] if limit else rows[offset:]
        if not (team or owner):
            con = await self.contacts_for([r["fqn"] for r in page])
            for r in page:
                r["owner"] = con.get(r["fqn"], {}).get("owner")
                r["team"] = con.get(r["fqn"], {}).get("team")
        return {"items": page, "total": total, "limit": limit, "offset": offset}

    async def teams(self) -> list[str]:
        """Distinct team names known to gov_tags (for the filter dropdown)."""
        try:
            rows = await self.ctx.db.fetch(
                "SELECT DISTINCT team FROM gov_tags_contacts WHERE team IS NOT NULL ORDER BY 1"
            )
        except Exception:
            return []
        return [r["team"] for r in rows if r["team"]]

    async def set_kind(self, fqn: str, kind: str) -> None:
        if kind not in KINDS:
            raise ValueError(f"invalid kind {kind!r}")
        parts = split_fqn(fqn)
        if not parts:
            raise ValueError(f"invalid fqn {fqn!r}")
        await self.ctx.db.execute(
            "INSERT INTO freshness_tables (catalog, schema_name, table_name, kind) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (catalog, schema_name, table_name) DO UPDATE SET kind = EXCLUDED.kind",
            *parts,
            kind,
        )

    # ---- feeders -------------------------------------------------------------------------------
    async def upsert_event(self, fqn: str, at: datetime, user: str | None, query_id: str | None) -> bool:
        parts = split_fqn(fqn)
        if not parts:
            return False
        n = await self.ctx.db.execute(
            "INSERT INTO freshness_tables (catalog, schema_name, table_name, kind, last_data_change_at, last_writer, "
            "last_query_id, source, last_checked_at) VALUES (%s, %s, %s, 'table', %s, %s, %s, 'event', now()) "
            "ON CONFLICT (catalog, schema_name, table_name) DO UPDATE SET "
            "last_data_change_at = EXCLUDED.last_data_change_at, last_writer = EXCLUDED.last_writer, "
            "last_query_id = EXCLUDED.last_query_id, source = 'event', dropped = false, last_checked_at = now() "
            f"WHERE {_NEWER}",
            *parts,
            at,
            user,
            query_id,
        )
        return n > 0

    async def upsert_snapshot(
        self, catalog: str, schema: str, table: str, at: datetime | None, snapshot_id: int | None
    ) -> None:
        await self.ctx.db.execute(
            "INSERT INTO freshness_tables (catalog, schema_name, table_name, kind, last_data_change_at, "
            "last_snapshot_id, source, last_checked_at) VALUES (%s, %s, %s, 'table', %s, %s, "
            "CASE WHEN %s::timestamptz IS NULL THEN NULL ELSE 'snapshot' END, now()) "
            "ON CONFLICT (catalog, schema_name, table_name) DO UPDATE SET "
            "kind = " + _KEEP_MV + ", dropped = false, last_checked_at = now(), "
            "last_snapshot_id = CASE WHEN EXCLUDED.last_data_change_at IS NOT NULL AND (" + _NEWER + ") "
            "THEN EXCLUDED.last_snapshot_id ELSE freshness_tables.last_snapshot_id END, "
            "source = CASE WHEN EXCLUDED.last_data_change_at IS NOT NULL AND (" + _NEWER + ") "
            "THEN 'snapshot' ELSE freshness_tables.source END, "
            "last_data_change_at = CASE WHEN EXCLUDED.last_data_change_at IS NOT NULL AND (" + _NEWER + ") "
            "THEN EXCLUDED.last_data_change_at ELSE freshness_tables.last_data_change_at END",
            catalog,
            schema,
            table,
            at,
            snapshot_id,
            at,
        )

    async def upsert_view(self, catalog: str, schema: str, table: str, at: datetime | None) -> None:
        await self.ctx.db.execute(
            "INSERT INTO freshness_tables (catalog, schema_name, table_name, kind, last_data_change_at, source, "
            "last_checked_at) VALUES (%s, %s, %s, 'view', %s, CASE WHEN %s::timestamptz IS NULL THEN NULL "
            "ELSE 'snapshot' END, now()) ON CONFLICT (catalog, schema_name, table_name) DO UPDATE SET "
            "kind = 'view', dropped = false, last_checked_at = now(), "
            "last_data_change_at = EXCLUDED.last_data_change_at, source = EXCLUDED.source "
            # managed-MV views are stamped by their refreshes; the newest upstream change is not their freshness
            "WHERE freshness_tables.kind <> 'mv'",
            catalog,
            schema,
            table,
            at,
            at,
        )

    async def latest_of(self, fqns: list[str]) -> datetime | None:
        keys = [split_fqn(f) for f in fqns]
        keys = [k for k in keys if k]
        if not keys:
            return None
        flat = [f"{c}.{s}.{t}" for c, s, t in keys]
        return await self.ctx.db.fetchval(
            "SELECT max(last_data_change_at) FROM freshness_tables "
            "WHERE kind <> 'view' AND NOT dropped AND catalog || '.' || schema_name || '.' || table_name = ANY(%s)",
            flat,
        )

    async def mark_dropped(self, catalog: str, present: list[tuple[str, str]]) -> int:
        """Flag rows of `catalog` that are no longer listed. `present` = [(schema, table)]."""
        flat = [f"{s}.{t}" for s, t in present]
        return await self.ctx.db.execute(
            "UPDATE freshness_tables SET dropped = true, last_checked_at = now() WHERE catalog = %s AND NOT dropped "
            "AND NOT (schema_name || '.' || table_name = ANY(%s))",
            catalog,
            flat,
        )

    # ---- settings ------------------------------------------------------------------------------
    async def get_settings(self) -> dict[str, Any]:
        out = dict(DEFAULT_SETTINGS)
        for r in await self.ctx.db.fetch("SELECT key, value FROM freshness_settings"):
            if r["key"] in DEFAULT_SETTINGS:
                out[r["key"]] = r["value"]
        return out

    async def put_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        for k, v in patch.items():
            if k not in DEFAULT_SETTINGS:
                continue
            await self.ctx.db.execute(
                "INSERT INTO freshness_settings (key, value) VALUES (%s, %s) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                k,
                Jsonb(v),
            )
        return await self.get_settings()

    # ---- optional COMMENT stamping -------------------------------------------------------------
    async def maybe_stamp(self, fqn: str, at: datetime, settings: dict[str, Any] | None = None) -> bool:
        """Merge {last_refreshed} into the table COMMENT (opt-in per schema, at most once per hour per table)."""
        settings = settings if settings is not None else await self.get_settings()
        parts = split_fqn(fqn)
        trino = self.ctx.trino
        if not (settings.get("stamp_comments") and parts and trino):
            return False
        cat, sch, tbl = parts
        allow = {str(s).lower() for s in settings.get("stamp_schemas") or []}
        if f"{cat}.{sch}" not in allow and sch not in allow:
            return False
        claimed = await self.ctx.db.fetchval(
            "UPDATE freshness_tables SET last_stamped_at = now() WHERE catalog = %s AND schema_name = %s "
            "AND table_name = %s AND kind = 'table' AND (last_stamped_at IS NULL OR "
            "last_stamped_at < now() - make_interval(secs => %s)) RETURNING 1",
            cat,
            sch,
            tbl,
            float(STAMP_MIN_INTERVAL_S),
        )
        if not claimed:
            return False
        from console_api.core.sqlsafe import qualified, sql_literal

        try:
            ref = qualified(cat, sch, tbl)
            res = await trino.execute_checked(
                "SELECT comment FROM system.metadata.table_comments WHERE catalog_name = "
                f"{sql_literal(cat)} AND schema_name = {sql_literal(sch)} AND table_name = {sql_literal(tbl)}",
                source="console-internal",
            )
            current = res.rows[0][0] if res.rows else None
            new = comments.merge_tail(current, {"last_refreshed": at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")})
            if new == (current or ""):
                return False
            await trino.execute_checked(f"COMMENT ON TABLE {ref} IS {sql_literal(new)}", source="console-freshness")
            return True
        except Exception:
            self.ctx.log.warning("comment stamp failed for %s", fqn, exc_info=True)
            return False


async def maybe_await(v: Any) -> Any:
    return await v if inspect.isawaitable(v) else v
