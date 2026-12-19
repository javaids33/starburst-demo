"""Iceberg access for the mirror: DDL, MERGE writers and readers (all through core.trino)."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from typing import Any

from ...core.sqlsafe import qualified, quote_ident, sql_literal

CATALOG = os.environ.get("CONSOLE_WORKFLOW_STATE_CATALOG", "iceberg")
SCHEMA = os.environ.get("CONSOLE_WORKFLOW_STATE_SCHEMA", "console_meta")
SOURCE_INTERNAL = "console-internal"
SOURCE_USER = "console-workflow_state_iceberg"
CHUNK = 100

DEF_COLS = ["workflow_id", "workflow_type", "version", "name", "definition_json", "author", "created_at",
            "content_hash", "cluster_id"]
RUN_COLS = ["run_id", "workflow_id", "workflow_type", "version", "state", "trigger", "started_at", "finished_at",
            "node_states_json", "cluster_id"]
TS = "timestamp(6) with time zone"
DEF_TYPES = {"version": "integer", "created_at": TS}
RUN_TYPES = {"version": "integer", "started_at": TS, "finished_at": TS}


def table(name: str) -> str:
    return qualified(CATALOG, SCHEMA, name)


def iso(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        if v.tzinfo is None:
            v = v.replace(tzinfo=UTC)
        return v.astimezone(UTC).isoformat()
    return str(v)


def lit(v: Any, typ: str = "varchar") -> str:
    """Typed Trino literal (typed so an all-NULL VALUES column still has a type)."""
    if typ == TS:
        s = iso(v)
        if s is None:
            return f"CAST(NULL AS {TS})"
        return f"CAST(from_iso8601_timestamp({sql_literal(s)}) AS {TS})"
    if v is None:
        return f"CAST(NULL AS {typ})"
    if typ == "integer":
        return f"CAST({int(v)} AS integer)"
    return sql_literal(str(v))


def _values(rows: list[dict[str, Any]], cols: list[str], types: dict[str, str]) -> str:
    return ", ".join("(" + ", ".join(lit(r.get(c), types.get(c, "varchar")) for c in cols) + ")" for r in rows)


def ddl() -> list[str]:
    s = f"{quote_ident(CATALOG)}.{quote_ident(SCHEMA)}"
    return [
        f"CREATE SCHEMA IF NOT EXISTS {s}",
        f"CREATE TABLE IF NOT EXISTS {table('workflow_definitions')} ("
        "workflow_id varchar, workflow_type varchar, version integer, name varchar, definition_json varchar, "
        f"author varchar, created_at {TS}, content_hash varchar, cluster_id varchar)",
        f"CREATE TABLE IF NOT EXISTS {table('workflow_runs')} ("
        "run_id varchar, workflow_id varchar, workflow_type varchar, version integer, state varchar, "
        f"\"trigger\" varchar, started_at {TS}, finished_at {TS}, node_states_json varchar, cluster_id varchar) "
        "WITH (partitioning = ARRAY['day(started_at)'])",
    ]


async def ensure_tables(ctx: Any) -> None:
    for sql in ddl():
        await ctx.trino.execute_checked(sql, source=SOURCE_INTERNAL)


def merge_definitions_sql(rows: list[dict[str, Any]]) -> str:
    """Insert-if-absent keyed by (cluster, type, id, content_hash [, version]); managed MVs ignore the version."""
    cols = ", ".join(quote_ident(c) for c in DEF_COLS)
    src_cols = ", ".join("s." + quote_ident(c) for c in DEF_COLS)
    return (
        f"MERGE INTO {table('workflow_definitions')} t USING (VALUES {_values(rows, DEF_COLS, DEF_TYPES)}) "
        f"AS s({cols}) "
        "ON t.cluster_id = s.cluster_id AND t.workflow_type = s.workflow_type AND t.workflow_id = s.workflow_id "
        "AND t.content_hash = s.content_hash AND (t.version = s.version OR s.workflow_type = 'managed_mv') "
        f"WHEN NOT MATCHED THEN INSERT ({cols}) VALUES ({src_cols})"
    )


def merge_runs_sql(rows: list[dict[str, Any]]) -> str:
    cols = ", ".join(quote_ident(c) for c in RUN_COLS)
    src_cols = ", ".join("s." + quote_ident(c) for c in RUN_COLS)
    return (
        f"MERGE INTO {table('workflow_runs')} t USING (VALUES {_values(rows, RUN_COLS, RUN_TYPES)}) "
        f"AS s({cols}) ON t.run_id = s.run_id AND t.cluster_id = s.cluster_id "
        "WHEN MATCHED THEN UPDATE SET state = s.state, finished_at = s.finished_at, "
        "node_states_json = s.node_states_json "
        f"WHEN NOT MATCHED THEN INSERT ({cols}) VALUES ({src_cols})"
    )


async def merge_definitions(ctx: Any, rows: list[dict[str, Any]]) -> None:
    for i in range(0, len(rows), CHUNK):
        await ctx.trino.execute_checked(merge_definitions_sql(rows[i:i + CHUNK]), source=SOURCE_INTERNAL)


async def merge_runs(ctx: Any, rows: list[dict[str, Any]]) -> None:
    for i in range(0, len(rows), CHUNK):
        await ctx.trino.execute_checked(merge_runs_sql(rows[i:i + CHUNK]), source=SOURCE_INTERNAL)


def as_of_clause(as_of: datetime | None) -> str:
    if as_of is None:
        return ""
    if as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=UTC)
    return " FOR TIMESTAMP AS OF TIMESTAMP '" + as_of.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f") + " UTC'"


def select_definitions_sql(cluster_id: str, workflow_id: str | None = None, workflow_type: str | None = None,
                           as_of: datetime | None = None) -> str:
    where = [f"cluster_id = {sql_literal(cluster_id)}"]
    if workflow_id is not None:
        where.append(f"workflow_id = {sql_literal(workflow_id)}")
    if workflow_type:
        where.append(f"workflow_type = {sql_literal(workflow_type)}")
    return (
        "SELECT workflow_id, workflow_type, version, name, definition_json, author, "
        "to_iso8601(created_at) AS created_at, content_hash "
        f"FROM {table('workflow_definitions')}{as_of_clause(as_of)} WHERE {' AND '.join(where)} "
        "ORDER BY workflow_type, workflow_id, version, created_at"
    )


async def read_definitions(ctx: Any, cluster_id: str, workflow_id: str | None = None,
                           workflow_type: str | None = None, as_of: datetime | None = None) -> list[dict[str, Any]]:
    res = await ctx.trino.execute_checked(
        select_definitions_sql(cluster_id, workflow_id, workflow_type, as_of), source=SOURCE_USER)
    names = [c.name for c in res.columns] or [
        "workflow_id", "workflow_type", "version", "name", "definition_json", "author", "created_at", "content_hash"]
    out = []
    for row in res.rows:
        d = dict(zip(names, row, strict=False))
        d["definition"] = json.loads(d.pop("definition_json")) if d.get("definition_json") else None
        out.append(d)
    return out


async def maintain(ctx: Any) -> list[dict[str, Any]]:
    out = []
    for t in ("workflow_definitions", "workflow_runs"):
        sql = f"ALTER TABLE {table(t)} EXECUTE optimize"
        res = await ctx.trino.execute(sql, source=SOURCE_INTERNAL)
        out.append({"table": f"{CATALOG}.{SCHEMA}.{t}", "ok": res.error is None,
                    "error": res.error.message if res.error else None})
    return out
