"""gov_inventory crawler: catalog object inventory (catalog, schema, table, view, column) for governance.

One crawl lists every catalog (except the excluded ones), reads information_schema and
system.metadata.table_comments per catalog, and writes each catalog in its own transaction. A failing catalog is
logged and skipped, so its rows are left as they were. Rows not seen in a successful catalog crawl are flagged
dropped=true. Catalogs that vanish from the catalog list are flagged dropped as well.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from console_api.core.sqlsafe import fqn, sql_literal

log = logging.getLogger("console.gov_inventory")

SOURCE = "console-internal"
EXCLUDED_CATALOGS = frozenset({"system", "jmx"})
EXCLUDED_SCHEMAS = frozenset({"information_schema"})
LEVELS = ("catalog", "schema", "table", "view", "column")

_crawl_lock = asyncio.Lock()


class CrawlError(Exception):
    pass


@dataclass
class CatalogResult:
    catalog: str
    status: str  # ok | failed | skipped
    objects: int = 0
    dropped: int = 0
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"catalog": self.catalog, "status": self.status, "objects": self.objects,
                "dropped": self.dropped, "error": self.error}


@dataclass
class CrawlSummary:
    started_at: str
    finished_at: str | None = None
    status: str = "ok"  # ok | partial | failed
    error: str | None = None
    catalogs: list[CatalogResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"started_at": self.started_at, "finished_at": self.finished_at, "status": self.status,
                "error": self.error, "catalogs": [c.to_dict() for c in self.catalogs]}


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _clean_comment(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value)
    return s if s.strip() else None


def build_rows(
    catalog: str,
    schemas: list[str],
    tables: list[tuple[str, str, str]],
    columns: list[tuple[str, str, str, str, Any]],
    table_comments: dict[tuple[str, str], Any],
    crawled_at: datetime,
) -> list[tuple[Any, ...]]:
    """Pure: turn crawl results into gov_inventory_objects rows (in insert column order).

    tables: (schema, table, table_type) where table_type is the information_schema table_type.
    columns: (schema, table, column, data_type, comment).
    Metadata-table names ($suffix) are skipped; duplicate fqns within the catalog keep the first row.
    """
    catalog = catalog.lower()
    rows: list[tuple[Any, ...]] = []
    seen: set[str] = set()

    def add(level: str, key: str, schema: str | None, table: str | None, column: str | None,
            data_type: str | None, comment: str | None) -> None:
        if key in seen:
            return
        seen.add(key)
        rows.append((key, level, catalog, schema, table, column, data_type, comment, crawled_at))

    add("catalog", catalog, None, None, None, None, None)

    table_levels: set[tuple[str, str]] = set()
    for schema in sorted({s for s in schemas if s not in EXCLUDED_SCHEMAS}):
        add("schema", fqn(catalog, schema), schema, None, None, None, None)

    for schema, table, table_type in sorted(tables):
        if schema in EXCLUDED_SCHEMAS or "$" in table:
            continue
        level = "view" if "VIEW" in (table_type or "").upper() else "table"
        key = fqn(catalog, schema, table)
        table_levels.add((schema, table))
        add(level, key, schema, table, None, None, _clean_comment(table_comments.get((schema, table))))

    for schema, table, column, data_type, comment in sorted(columns, key=lambda c: (c[0], c[1], c[2])):
        if (schema, table) not in table_levels:
            continue
        add("column", fqn(catalog, schema, table, column), schema, table, column,
            data_type, _clean_comment(comment))
    return rows


UPSERT_SQL = """
INSERT INTO gov_inventory_objects
    (fqn, level, catalog, schema_name, table_name, column_name, data_type, trino_comment, last_seen_at, dropped)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, false)
ON CONFLICT (fqn) DO UPDATE SET
    level = EXCLUDED.level,
    catalog = EXCLUDED.catalog,
    schema_name = EXCLUDED.schema_name,
    table_name = EXCLUDED.table_name,
    column_name = EXCLUDED.column_name,
    data_type = EXCLUDED.data_type,
    trino_comment = EXCLUDED.trino_comment,
    last_seen_at = EXCLUDED.last_seen_at,
    dropped = false
"""

DROP_CATALOG_SQL = """
UPDATE gov_inventory_objects SET dropped = true
WHERE catalog = %s AND NOT dropped AND last_seen_at < %s
"""

DROP_VANISHED_SQL = """
UPDATE gov_inventory_objects SET dropped = true
WHERE NOT dropped AND NOT (catalog = ANY(%s))
"""


async def _query(ctx: Any, sql: str) -> list[list[Any]]:
    res = await ctx.trino.execute(sql, user=ctx.settings.trino_user, source=SOURCE)
    if res.error is not None:
        raise CrawlError(res.error.message)
    return [list(r) for r in res.rows]


async def list_catalogs(ctx: Any) -> list[str]:
    rows = await _query(ctx, "SELECT catalog_name FROM system.metadata.catalogs ORDER BY catalog_name")
    return [str(r[0]).lower() for r in rows if r and r[0]]


async def crawl_catalog(ctx: Any, catalog: str, crawled_at: datetime) -> CatalogResult:
    """Read one catalog from Trino and write it in one transaction. Raises on any failure (nothing written)."""
    cat = _quote(catalog)
    schemas = [str(r[0]) for r in await _query(
        ctx, f"SELECT schema_name FROM {cat}.information_schema.schemata WHERE schema_name <> 'information_schema'")]
    tables = [(str(r[0]), str(r[1]), str(r[2])) for r in await _query(
        ctx, f"SELECT table_schema, table_name, table_type FROM {cat}.information_schema.tables "
             "WHERE table_schema <> 'information_schema'")]
    columns = [(str(r[0]), str(r[1]), str(r[2]), str(r[3]), r[4]) for r in await _query(
        ctx, f"SELECT table_schema, table_name, column_name, data_type, comment FROM {cat}.information_schema.columns "
             "WHERE table_schema <> 'information_schema'")]
    comments = {(str(r[0]), str(r[1])): r[2] for r in await _query(
        ctx, "SELECT schema_name, table_name, comment FROM system.metadata.table_comments "
             f"WHERE catalog_name = {sql_literal(catalog)}")}

    rows = build_rows(catalog, schemas, tables, columns, comments, crawled_at)
    async with ctx.db.transaction() as tx:
        if rows:
            await tx.executemany(UPSERT_SQL, rows)
        dropped = await tx.execute(DROP_CATALOG_SQL, catalog, crawled_at)
    return CatalogResult(catalog=catalog, status="ok", objects=len(rows), dropped=int(dropped or 0))


async def crawl(ctx: Any) -> CrawlSummary:
    """Crawl every non-excluded catalog. Never raises; the summary carries per-catalog outcomes."""
    crawled_at = datetime.now(UTC)
    summary = CrawlSummary(started_at=crawled_at.isoformat())
    async with _crawl_lock:
        if ctx.trino is None:
            summary.status, summary.error = "failed", "trino client unavailable"
        else:
            try:
                catalogs = await list_catalogs(ctx)
            except Exception as e:  # noqa: BLE001 - reported in the summary, never raised
                log.warning("gov_inventory: catalog listing failed: %s", e)
                summary.status, summary.error = "failed", f"catalog listing failed: {e}"
                catalogs = []
            if catalogs:
                for catalog in catalogs:
                    if catalog in EXCLUDED_CATALOGS:
                        summary.catalogs.append(CatalogResult(catalog, "skipped"))
                        continue
                    try:
                        summary.catalogs.append(await crawl_catalog(ctx, catalog, crawled_at))
                    except Exception as e:  # noqa: BLE001 - one bad catalog must not abort the others
                        log.warning("gov_inventory: crawl of catalog %s failed: %s", catalog, e)
                        summary.catalogs.append(CatalogResult(catalog, "failed", error=str(e)[:500]))
                try:
                    await ctx.db.execute(DROP_VANISHED_SQL, catalogs)
                except Exception as e:  # noqa: BLE001
                    log.warning("gov_inventory: flagging vanished catalogs failed: %s", e)
                if any(c.status == "failed" for c in summary.catalogs):
                    summary.status = "partial"
    summary.finished_at = datetime.now(UTC).isoformat()
    return summary
