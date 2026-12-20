"""explorer_search core logic: crawl the catalogs into `explorer_search_index`, and ranked search over it.

Crawl (per catalog, source console-internal): information_schema.tables + columns, system.metadata.table_comments,
and the shared saved queries (query_editor_saved). Upserts are batched; rows the crawl did not see again are
deleted for catalogs that crawled cleanly. A catalog that fails keeps its previous rows.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime
from typing import Any

from console_api.core.context import Ctx
from console_api.core.sqlsafe import fqn, quote_ident, sql_literal
from console_api.core.tags import console_tags

log = logging.getLogger("console.explorer_search")

FEATURE_ID = "explorer_search"
INTERNAL_SOURCE = "console-internal"
SKIP_CATALOGS = frozenset({"system", "jmx"})
SKIP_SCHEMAS = frozenset({"information_schema", "system", "console_meta", "console", "console_public"})
_SCHEMAS_SQL = ", ".join("'" + x + "'" for x in sorted(SKIP_SCHEMAS))
OBJECT_TYPES = ("table", "view", "column", "saved")
CATALOG_TYPES = ("table", "view", "column")
BATCH = 2000
CRAWL_TIMEOUT_S = 300.0
SAVED_PREFIX = "saved:"

_TOKEN_RE = re.compile(r"[0-9A-Za-z]+")
_LIKE_ESCAPES = str.maketrans({"\\": "\\\\", "%": "\\%", "_": "\\_"})

_reindex_lock: asyncio.Lock | None = None
_last_run: dict[str, Any] | None = None


class CrawlError(Exception):
    """A catalog or the catalog listing could not be read."""


def last_run() -> dict[str, Any] | None:
    return dict(_last_run) if _last_run else None


def _lock() -> asyncio.Lock:
    global _reindex_lock
    if _reindex_lock is None:
        _reindex_lock = asyncio.Lock()
    return _reindex_lock


# ---------------------------------------------------------------- crawl


async def _trino_rows(ctx: Ctx, sql: str) -> list[list[Any]]:
    if ctx.trino is None:
        raise CrawlError("trino client unavailable")
    res = await ctx.trino.execute(
        sql,
        user=ctx.settings.trino_user,
        source=INTERNAL_SOURCE,
        client_tags=console_tags(FEATURE_ID),
        timeout_s=CRAWL_TIMEOUT_S,
    )
    if res.error:
        raise CrawlError(res.error.message)
    return list(res.rows or [])


async def list_catalogs(ctx: Ctx) -> list[str]:
    rows = await _trino_rows(ctx, "SELECT catalog_name FROM system.metadata.catalogs")
    return sorted({str(r[0]) for r in rows if r and r[0]})


def _object_rows(
    catalog: str, tables: list[list[Any]], comments: list[list[Any]], columns: list[list[Any]]
) -> list[tuple[str, str, str, str, str]]:
    """Build (object_type, fqn, name, column_name, comment) tuples from the three crawl results."""
    table_comment = {(str(s), str(t)): (c or "") for s, t, c in comments}
    out: list[tuple[str, str, str, str, str]] = []
    known: set[tuple[str, str]] = set()
    for schema, table, ttype in tables:
        schema, table = str(schema), str(table)
        if schema.lower() in SKIP_SCHEMAS or "$" in table:
            continue
        known.add((schema, table))
        obj_type = "view" if str(ttype or "").upper() == "VIEW" else "table"
        name = table.lower()
        out.append((obj_type, fqn(catalog, schema, table), name, "", table_comment.get((schema, table), "") or ""))
    for schema, table, column, comment in columns:
        schema, table, column = str(schema), str(table), str(column)
        if (schema, table) not in known:
            continue
        col = column.lower()
        out.append(("column", fqn(catalog, schema, table), col, col, comment or ""))
    seen: dict[tuple[str, str, str], tuple[str, str, str, str, str]] = {}
    for row in out:
        seen[(row[0], row[1], row[3])] = row
    return list(seen.values())


async def _upsert(ctx: Ctx, rows: list[tuple[str, str, str, str, str]], stamp: datetime) -> int:
    done = 0
    for i in range(0, len(rows), BATCH):
        chunk = rows[i : i + BATCH]
        if not chunk:
            continue
        await ctx.db.execute(
            """
            INSERT INTO explorer_search_index (object_type, fqn, name, column_name, comment, updated_at)
            SELECT o, f, n, c, cm, %s::timestamptz
            FROM unnest(%s::text[], %s::text[], %s::text[], %s::text[], %s::text[]) AS u(o, f, n, c, cm)
            ON CONFLICT (object_type, fqn, column_name) DO UPDATE
                SET name = EXCLUDED.name, comment = EXCLUDED.comment, updated_at = EXCLUDED.updated_at
            """,
            stamp,
            [r[0] for r in chunk],
            [r[1] for r in chunk],
            [r[2] for r in chunk],
            [r[3] for r in chunk],
            [r[4] for r in chunk],
        )
        done += len(chunk)
    return done


async def _crawl_catalog(ctx: Ctx, catalog: str, stamp: datetime) -> dict[str, int]:
    c = quote_ident(catalog)
    tables = await _trino_rows(
        ctx,
        f"SELECT table_schema, table_name, table_type FROM {c}.information_schema.tables "
        f"WHERE table_schema NOT IN ({_SCHEMAS_SQL})",
    )
    columns = await _trino_rows(
        ctx,
        f"SELECT table_schema, table_name, column_name, comment FROM {c}.information_schema.columns "
        f"WHERE table_schema NOT IN ({_SCHEMAS_SQL})",
    )
    comments = await _trino_rows(
        ctx,
        "SELECT schema_name, table_name, comment FROM system.metadata.table_comments "
        f"WHERE catalog_name = {sql_literal(catalog)}",
    )
    rows = _object_rows(catalog, tables, comments, columns)
    written = await _upsert(ctx, rows, stamp)
    # Rows of this catalog that the crawl did not see again have vanished from Trino.
    await ctx.db.execute(
        "DELETE FROM explorer_search_index WHERE object_type = ANY(%s::text[]) "
        "AND starts_with(fqn, %s) AND updated_at < %s::timestamptz",
        list(CATALOG_TYPES),
        catalog.lower() + ".",
        stamp,
    )
    return {
        "tables": sum(1 for r in rows if r[0] in ("table", "view")),
        "columns": sum(1 for r in rows if r[0] == "column"),
        "written": written,
    }


async def _saved_table_exists(ctx: Ctx) -> bool:
    return bool(await ctx.db.fetchval("SELECT to_regclass('query_editor_saved') IS NOT NULL AS ok"))


async def _sync_saved(ctx: Ctx, stamp: datetime) -> int:
    """Index shared query_editor_saved rows (title as name, description as comment). Vanished rows are removed."""
    count = 0
    if await _saved_table_exists(ctx):
        rows = await ctx.db.fetch("SELECT id, title, description FROM query_editor_saved")
        tuples = [("saved", f"{SAVED_PREFIX}{r['id']}", str(r["title"]), "", r.get("description") or "") for r in rows]
        count = await _upsert(ctx, tuples, stamp)
    await ctx.db.execute(
        "DELETE FROM explorer_search_index WHERE object_type = 'saved' AND updated_at < %s::timestamptz", stamp
    )
    return count


async def reindex(ctx: Ctx) -> dict[str, Any]:
    """Full rebuild of the index. Serialised per process; the worker and POST /reindex share it."""
    global _last_run
    async with _lock():
        started = datetime.now(UTC)
        catalogs = await list_catalogs(ctx)
        if not catalogs:
            raise CrawlError("catalog listing returned no catalogs; index left unchanged")
        stats: dict[str, Any] = {"catalogs": {}, "errors": {}, "tables": 0, "columns": 0}
        for catalog in catalogs:
            if catalog in SKIP_CATALOGS:
                continue
            try:
                counts = await _crawl_catalog(ctx, catalog, started)
            except Exception as e:  # keep the catalog's previous rows; report it
                msg = str(e) or type(e).__name__
                stats["errors"][catalog] = msg
                log.warning("explorer_search crawl of %s failed: %s", catalog, msg)
                continue
            stats["catalogs"][catalog] = counts
            stats["tables"] += counts["tables"]
            stats["columns"] += counts["columns"]
        # Catalogs that no longer exist in Trino.
        await ctx.db.execute(
            "DELETE FROM explorer_search_index WHERE object_type = ANY(%s::text[]) "
            "AND NOT (split_part(fqn, '.', 1) = ANY(%s::text[]))",
            list(CATALOG_TYPES),
            [c.lower() for c in catalogs],
        )
        # Rows indexed before the exclusion existed (system schemas, metadata tables, system catalogs).
        await ctx.db.execute(
            "DELETE FROM explorer_search_index WHERE object_type = ANY(%s::text[]) AND "
            "(split_part(fqn, '.', 1) = ANY(%s::text[]) OR split_part(fqn, '.', 2) = ANY(%s::text[]) "
            "OR strpos(fqn, '$') > 0)",
            list(CATALOG_TYPES), sorted(SKIP_CATALOGS), sorted(SKIP_SCHEMAS),
        )
        stats["saved"] = await _sync_saved(ctx, started)
        finished = datetime.now(UTC)
        stats["started_at"] = started.isoformat()
        stats["finished_at"] = finished.isoformat()
        stats["duration_s"] = round((finished - started).total_seconds(), 3)
        _last_run = {k: stats[k] for k in ("started_at", "finished_at", "duration_s", "tables", "columns", "saved")}
        _last_run["errors"] = dict(stats["errors"])
        return stats


async def status(ctx: Ctx) -> dict[str, Any]:
    rows = await ctx.db.fetch(
        "SELECT object_type, count(*)::bigint AS n FROM explorer_search_index GROUP BY object_type"
    )
    counts = {t: 0 for t in OBJECT_TYPES}
    for r in rows:
        counts[str(r["object_type"])] = int(r["n"])
    return {"counts": counts, "last_run": last_run()}


# ---------------------------------------------------------------- search


def parse_types(raw: str | None) -> list[str] | None:
    """Comma-separated object types; None means all. Raises ValueError on an unknown type."""
    if raw is None or not raw.strip():
        return None
    out: list[str] = []
    for t in raw.split(","):
        t = t.strip().lower()
        if not t:
            continue
        if t not in OBJECT_TYPES:
            raise ValueError(f"unknown type {t!r}; expected a subset of {', '.join(OBJECT_TYPES)}")
        if t not in out:
            out.append(t)
    return out or None


def tsquery_for(q: str) -> str | None:
    """Prefix tsquery over alphanumeric tokens: 'cust nat' -> 'cust:* & nat:*'. None when no tokens."""
    tokens = [t.lower() for t in _TOKEN_RE.findall(q)]
    if not tokens:
        return None
    return " & ".join(f"{t}:*" for t in tokens)


def _like(q: str) -> str:
    return "%" + q.translate(_LIKE_ESCAPES) + "%"


async def _has_relation(ctx: Ctx, name: str) -> bool:
    return bool(await ctx.db.fetchval(f"SELECT to_regclass('{name}') IS NOT NULL AS ok"))


_FILTER_RE = re.compile(r'\b(tag|owner|team|domain):(?:"([^"]+)"|(\S+))', re.IGNORECASE)
FILTER_KEYS = ("tag", "owner", "team", "domain")


def parse_query(q: str) -> tuple[str, dict[str, list[str]]]:
    """Split 'customer tag:contains_pii owner:alice' into (free text, {filter: [values]}).

    tag: matches a governance tag key, a value or key=value; owner:/team: read gov_tags_contacts;
    domain: reads the 'domain' tag. Values may be quoted. Filters are ANDed.
    """
    filters: dict[str, list[str]] = {}

    def take(m: re.Match[str]) -> str:
        filters.setdefault(m.group(1).lower(), []).append((m.group(2) or m.group(3)).strip())
        return " "

    text = _FILTER_RE.sub(take, q)
    return " ".join(text.split()), filters


def _filter_clauses(filters: dict[str, list[str]], params: dict[str, Any], has_gov: bool) -> list[str]:
    """SQL predicates over gov_tags for the parsed filters. Without gov_tags tables nothing can match."""
    if not filters:
        return []
    if not has_gov:
        return ["false"]
    # A tag/contact applies to the object itself, its column fqn, or its schema.
    target = (
        "(x.fqn = i.fqn OR x.fqn = i.fqn || '.' || i.column_name "
        "OR x.fqn = split_part(i.fqn, '.', 1) || '.' || split_part(i.fqn, '.', 2))"
    )
    out: list[str] = []
    n = 0
    for kind, values in filters.items():
        for v in values:
            n += 1
            key = f"f{n}"
            if kind == "tag":
                if "=" in v:
                    k, _, val = v.partition("=")
                    params[key + "k"], params[key + "v"] = k.lower(), val.lower()
                    out.append(
                        "EXISTS (SELECT 1 FROM gov_tags_tags x WHERE "
                        + target
                        + f" AND lower(x.key) = %({key}k)s AND lower(x.value) = %({key}v)s)"
                    )
                else:
                    params[key] = v.lower()
                    out.append(
                        "EXISTS (SELECT 1 FROM gov_tags_tags x WHERE "
                        + target
                        + f" AND (lower(x.key) = %({key})s OR lower(x.value) = %({key})s))"
                    )
            elif kind == "domain":
                params[key] = v.lower()
                out.append(
                    "EXISTS (SELECT 1 FROM gov_tags_tags x WHERE "
                    + target
                    + f" AND lower(x.key) = 'domain' AND lower(x.value) = %({key})s)"
                )
            else:  # owner / team
                params[key] = v.lower()
                out.append(
                    "EXISTS (SELECT 1 FROM gov_tags_contacts x WHERE "
                    + target
                    + f" AND lower(x.{kind}) = %({key})s)"
                )
    return out


async def search(
    ctx: Ctx, *, q: str, user: str, types: list[str] | None, limit: int, offset: int = 0
) -> dict[str, Any]:
    q = q.strip()
    text, filters = parse_query(q)
    if not text and not filters:
        return {"items": [], "total": 0, "offset": offset}
    has_pop = await _has_relation(ctx, "usage_popularity")
    has_saved = await _saved_table_exists(ctx)
    has_gov = await _has_relation(ctx, "gov_tags_tags") and await _has_relation(ctx, "gov_tags_contacts")
    tsq = tsquery_for(text)

    params: dict[str, Any] = {
        "q": text,
        "like": _like(text),
        "limit": int(limit),
        "offset": int(max(offset, 0)),
        "user": user,
        "types": types or list(OBJECT_TYPES),
    }
    match: list[str] = []
    if text:
        match = ["i.name ILIKE %(like)s", "i.name %% %(q)s"]
        if tsq:
            params["tsq"] = tsq
            match.insert(0, "i.tsv @@ to_tsquery('simple', %(tsq)s)")
    where_extra = [f"({' OR '.join(match)})"] if match else []
    where_extra += _filter_clauses(filters, params, has_gov)
    rank = "ts_rank(i.tsv, to_tsquery('simple', %(tsq)s))" if tsq else "0.0"
    sim = "similarity(i.name, %(q)s)" if text else "0.0"
    exact = "CASE WHEN lower(i.name) = lower(%(q)s) THEN 1.0 ELSE 0.0 END" if text else "0.0"
    reads = "coalesce(p.reads_30d, 0)" if has_pop else "0"
    pop_join = "LEFT JOIN usage_popularity p ON p.fqn = i.fqn" if has_pop else ""
    if has_gov:
        # Certified objects float up; unread *_legacy objects sink.
        certified = (
            "CASE WHEN EXISTS (SELECT 1 FROM gov_tags_tags g WHERE g.fqn = i.fqn AND lower(g.key) = 'certified' "
            "AND lower(g.value) IN ('true', 'yes', '1', 'certified')) THEN 1.5 ELSE 0.0 END"
        )
    else:
        certified = "0.0"
    legacy = f"CASE WHEN i.name ILIKE '%%\\_legacy' AND {reads} = 0 THEN 1.5 ELSE 0.0 END"
    if has_saved:
        saved_cols = "s.sql AS saved_sql, s.catalog AS saved_catalog, s.schema_name AS saved_schema"
        saved_join = (
            "LEFT JOIN query_editor_saved s ON i.object_type = 'saved' AND s.id::text = substring(i.fqn from 7)"
        )
        visible = "(i.object_type <> 'saved' OR s.shared OR s.owner = %(user)s)"
    else:
        saved_cols = "NULL::text AS saved_sql, NULL::text AS saved_catalog, NULL::text AS saved_schema"
        saved_join = ""
        visible = "i.object_type <> 'saved'"
    where = "".join(f"\n          AND {w}" for w in where_extra)
    sql = f"""
        SELECT i.object_type, i.fqn, i.name, i.column_name, i.comment, i.updated_at,
               {reads}::bigint AS reads_30d,
               ({rank} + {sim}
                + {exact}
                + ln(1 + {reads}::double precision)
                + {certified}
                - {legacy}
                + CASE WHEN i.object_type = 'column' THEN -0.5 ELSE 0.0 END) AS score,
               {saved_cols},
               count(*) OVER () AS total_count
        FROM explorer_search_index i
        {saved_join}
        {pop_join}
        WHERE i.object_type = ANY(%(types)s::text[])
          AND {visible}{where}
        ORDER BY score DESC, i.name, i.fqn, i.column_name
        LIMIT %(limit)s OFFSET %(offset)s
    """
    sql_pos, args = _positional(sql, params)
    rows = await ctx.db.fetch(sql_pos, *args)
    total = int(rows[0]["total_count"]) if rows else 0
    return {"items": [_item(r) for r in rows], "total": total, "offset": int(max(offset, 0))}


def _positional(sql: str, params: dict[str, Any]) -> tuple[str, tuple[Any, ...]]:
    """Rewrite %(name)s placeholders to psycopg positional %s, one argument per occurrence, in order."""
    names = re.findall(r"%\((\w+)\)s", sql)
    return re.sub(r"%\((\w+)\)s", "%s", sql), tuple(params[n] for n in names)


def _item(r: dict[str, Any]) -> dict[str, Any]:
    obj = str(r["object_type"])
    fq = str(r["fqn"])
    item: dict[str, Any] = {
        "object_type": obj,
        "fqn": fq,
        "name": r["name"],
        "column_name": r["column_name"] or None,
        "comment": r["comment"] or "",
        "reads_30d": int(r["reads_30d"] or 0),
        "score": round(float(r["score"] or 0.0), 4),
        "updated_at": r["updated_at"].isoformat() if r.get("updated_at") else None,
        "saved_id": None,
        "saved": None,
    }
    if obj == "saved":
        item["saved_id"] = fq[len(SAVED_PREFIX) :]
        item["saved"] = {
            "sql": r.get("saved_sql"),
            "catalog": r.get("saved_catalog"),
            "schema_name": r.get("saved_schema"),
        }
    return item
