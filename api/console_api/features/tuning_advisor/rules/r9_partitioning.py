"""R9 partition suggestions: most-filtered columns (sqlglot over query_events SQL) vs the table's partition spec.

Adaptive-Partitioning idea: columns that show up most often in WHERE / JOIN predicates are partition candidates.
Date/timestamp columns used in range predicates -> day(col); other equality/IN columns -> bucket(16, col).
Already-partitioned tables are checked for `$partitions` skew.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

import sqlglot
from sqlglot import exp

from console_api.core import sqlsafe

from . import Finding, Window, change

RULE_ID = "R9"
MIN_QUERIES = 5
MIN_SHARE = 0.5  # column must appear in the predicates of at least this share of the table's queries
MAX_TABLES = 200  # a tiny cap hid filter-heavy but moderately used tables behind busier ones (see r5)
BUCKETS = 16
SKEW_RATIO = 10.0
MIN_PARTITIONS = 4
SOURCE = "console-tuning_advisor"
_DATE_TYPES = ("date", "timestamp")
# Connectors that cannot be partitioned via ALTER TABLE .. SET PROPERTIES, and metadata schemas.
SKIP_CATALOGS = frozenset({"system", "tpch", "tpcds", "jmx", "memory", "blackhole", "mysql", "postgresql"})
SKIP_SCHEMAS = frozenset({"information_schema"})


def partitionable(parts: tuple[str, ...]) -> bool:
    """False for catalogs/schemas that can never hold a partitioned (Iceberg/Hive) table."""
    return len(parts) == 3 and parts[0] not in SKIP_CATALOGS and parts[1] not in SKIP_SCHEMAS

TABLES_SQL = """
SELECT t AS table_fqn, count(*)::int AS n
  FROM query_events_completed, unnest(tables) AS t
 WHERE NOT internal AND source IS DISTINCT FROM 'console-tuning_advisor'
   AND state = 'FINISHED' AND query_type = 'SELECT' AND sql IS NOT NULL
   AND end_time > now() - make_interval(secs => %s)
 GROUP BY t HAVING count(*) >= %s
 ORDER BY count(*) DESC LIMIT %s
"""
PURGE_SQL = r"""
DELETE FROM tuning_advisor_findings
 WHERE rule_id = 'R9' AND status = 'open'
   AND (scope_name ~* '^"?(system|tpch|tpcds|jmx|memory|blackhole|mysql|postgresql)"?\.'
        OR scope_name ~* '\."?information_schema"?\.')
"""
QUERIES_SQL = """
SELECT query_id, sql FROM query_events_completed
 WHERE NOT internal AND source IS DISTINCT FROM 'console-tuning_advisor'
   AND state = 'FINISHED' AND query_type = 'SELECT' AND sql IS NOT NULL AND %s = ANY(tables)
   AND end_time > now() - make_interval(secs => %s)
 ORDER BY end_time DESC LIMIT 200
"""


def predicate_columns(sql: str, table_fqn: str) -> dict[str, str]:
    """{column: 'range' | 'eq'} for columns of `table_fqn` used in WHERE / JOIN ON predicates of `sql`."""
    want = sqlsafe.split_fqn(table_fqn)
    try:
        tree = sqlglot.parse_one(sql, read="trino")
    except Exception:
        return {}
    if tree is None:
        return {}
    out: dict[str, str] = {}
    for select in tree.find_all(exp.Select):
        aliases: dict[str, bool] = {}
        n_tables = 0
        for t in select.find_all(exp.Table):
            if t.find_ancestor(exp.Select) is not select:
                continue
            n_tables += 1
            parts = tuple(p.lower() for p in (t.catalog, t.db, t.name) if p)
            if not parts or want[-len(parts):] != parts:
                continue
            aliases[(t.alias or t.name).lower()] = True
            aliases[t.name.lower()] = True
        if not aliases:
            continue
        preds: list[exp.Expression] = []
        where = select.args.get("where")
        if where is not None:
            preds.append(where.this)
        for j in select.args.get("joins") or []:
            on = j.args.get("on")
            if on is not None:
                preds.append(on)
        for p in preds:
            for node in p.walk():
                kind = _pred_kind(node)
                if kind is None:
                    continue
                for col in node.find_all(exp.Column):
                    q = col.table.lower() if col.table else None
                    if (q is None and n_tables == 1) or (q is not None and q in aliases):
                        name = col.name.lower()
                        if out.get(name) != "range":
                            out[name] = kind
    return out


def _pred_kind(node: Any) -> str | None:
    if isinstance(node, (exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Between)):
        return "range"
    if isinstance(node, (exp.EQ, exp.In)):
        return "eq"
    return None


async def column_types(ctx: Any, parts: tuple[str, ...]) -> dict[str, str]:
    cat, schema, table = parts
    sqlsafe.validate_ident(cat)
    res = await ctx.trino.execute(
        f'SELECT column_name, data_type FROM "{cat}".information_schema.columns '
        f"WHERE table_schema = {sqlsafe.sql_literal(schema)} AND table_name = {sqlsafe.sql_literal(table)}",
        source=SOURCE, timeout_s=30,
    )
    if res.error:
        return {}
    return {str(r[0]).lower(): str(r[1]).lower() for r in res.rows}


async def current_partitioning(ctx: Any, parts: tuple[str, ...]) -> list[str] | None:
    """Columns in the Iceberg partition spec (None when the table is unreadable / not Iceberg)."""
    res = await ctx.trino.execute(
        f"SHOW CREATE TABLE {sqlsafe.qualified(*parts)}", source=SOURCE, timeout_s=30
    )
    if res.error or not res.rows:
        return None
    ddl = str(res.rows[0][0])
    if not re.search(r"\bWITH\s*\(.*\bformat\s*=", ddl, re.I | re.S):
        return None  # no file format property: not an Iceberg/Hive table (tpch, jdbc, views)
    m = re.search(r"partitioning\s*=\s*ARRAY\[(.*?)\]", ddl, re.I | re.S)
    if not m:
        return []
    cols = []
    for item in re.findall(r"'([^']*)'", m.group(1)):
        inner = re.search(r"\(([^)]*)\)", item)
        raw = inner.group(1).split(",")[-1] if inner else item
        cols.append(raw.strip().strip('"').lower())
    return cols


async def partition_skew(ctx: Any, parts: tuple[str, ...]) -> float | None:
    try:
        ref = sqlsafe.meta_table(*parts, "partitions")
        res = await ctx.trino.execute(
            f"SELECT count(*), max(record_count), avg(record_count) FROM {ref}",
            source=SOURCE, timeout_s=30,
        )
    except Exception:
        return None
    if res.error or not res.rows or not res.rows[0][0]:
        return None
    n, mx, avg = res.rows[0]
    if int(n) < MIN_PARTITIONS or not avg:
        return None
    return float(mx) / float(avg) if mx is not None else None


def transform_for(col: str, kind: str, dtype: str) -> str:
    if kind == "range" and dtype.startswith(_DATE_TYPES):
        return f"day({col})"
    return f"bucket({BUCKETS}, {col})"


async def evaluate(ctx: Any, window: Window) -> list[Finding]:
    out: list[Finding] = []
    # Drop open findings written by earlier versions for tables that cannot be partitioned.
    await ctx.db.execute(PURGE_SQL)
    for r in await ctx.db.fetch(TABLES_SQL, window.seconds, MIN_QUERIES, MAX_TABLES):
        tbl = r["table_fqn"]
        parts = sqlsafe.split_fqn(tbl)
        if not partitionable(parts):
            continue
        qrows = await ctx.db.fetch(QUERIES_SQL, tbl, window.seconds)
        counts: Counter[str] = Counter()
        kinds: dict[str, str] = {}
        by_col: dict[str, list[str]] = {}
        for q in qrows:
            for col, kind in predicate_columns(q["sql"], tbl).items():
                counts[col] += 1
                by_col.setdefault(col, []).append(q["query_id"])
                if kinds.get(col) != "range":
                    kinds[col] = kind
        if not counts:
            continue
        top, hits = counts.most_common(1)[0]
        if hits < MIN_QUERIES or hits / max(1, len(qrows)) < MIN_SHARE:
            continue
        spec = await current_partitioning(ctx, parts)
        if spec is None:
            continue
        types = await column_types(ctx, parts)
        dtype = types.get(top, "")
        suggestion = transform_for(top, kinds[top], dtype)
        evidence = [{"query_id": qid, "column": top, "predicate": kinds[top]} for qid in by_col[top][:5]]
        ref = sqlsafe.qualified(*parts)
        if top not in spec:
            sql = f"ALTER TABLE {ref} SET PROPERTIES partitioning = ARRAY['{suggestion}']"
            extra = f" (current partitioning: {', '.join(spec)})" if spec else " (currently unpartitioned)"
            out.append(
                Finding(
                    rule_id=RULE_ID, severity="warning" if not spec else "info",
                    scope_type="table", scope_name=tbl,
                    title=f"{tbl}: {top} is filtered in {hits}/{len(qrows)} queries but is not a partition column",
                    recommendation=(
                        f"Partition by {suggestion}{extra}. New partitioning applies to newly written data; run "
                        "EXECUTE optimize or rewrite the table to repartition existing files."
                    ),
                    evidence=evidence,
                    suggested_change=change("sql", "partitioning", spec or None, [suggestion], sql),
                )
            )
            continue
        skew = await partition_skew(ctx, parts)
        if skew is not None and skew > SKEW_RATIO:
            n_buckets = BUCKETS * 4 if suggestion.startswith("bucket") else BUCKETS
            finer = f"bucket({n_buckets}, {top})"
            sql = f"ALTER TABLE {ref} SET PROPERTIES partitioning = ARRAY['{suggestion}', '{finer}']"
            out.append(
                Finding(
                    rule_id=RULE_ID, severity="info", scope_type="table", scope_name=tbl,
                    title=f"{tbl}: partitions are skewed (largest is {skew:.0f}x the average)",
                    recommendation=f"Add a secondary bucket transform ({finer}) to spread the hot partitions.",
                    evidence=evidence,
                    suggested_change=change("sql", "partitioning", spec, [suggestion, finer], sql),
                )
            )
    return out
