"""Pure mapping of a Trino HTTP event-listener payload to a query_events row (no I/O)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from starkey_api.core.sqlnorm import fingerprint, plan_hash

try:  # canonical fqn helper (api_trino); fall back to the identical frozen rule
    from starkey_api.core.sqlsafe import fqn as _sqlsafe_fqn
except Exception:  # pragma: no cover - exercised only while api_trino is absent
    _sqlsafe_fqn = None

TERMINAL_STATES = ("FINISHED", "FAILED", "UNKNOWN")
WRITE_QUERY_TYPES = {"INSERT", "MERGE", "UPDATE", "DELETE", "DATA_DEFINITION", "ALTER_TABLE_EXECUTE"}
MAX_PLAN_BYTES = 2 * 1024 * 1024


def fqn(*parts: str | None) -> str:
    """Canonical fqn: lowercase, unquoted, dot-joined (core.sqlsafe.fqn when available)."""
    if _sqlsafe_fqn is not None:
        return _sqlsafe_fqn(*parts)
    return ".".join(p.lower() for p in parts if p)


def strip_meta(table: str) -> tuple[str, str | None]:
    base, _, kind = table.partition("$")
    return base, (kind or None)


def parse_csv(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [v.strip() for v in str(value).split(",") if v.strip()]


def parse_env_map(value: Any) -> dict[str, str]:
    if isinstance(value, dict):
        return {str(k): str(v) for k, v in value.items()}
    out: dict[str, str] = {}
    for item in parse_csv(value):
        k, _, v = item.partition("=")
        if k.strip() and v.strip():
            out[k.strip()] = v.strip()
    return out


def parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


@dataclass
class MappedEvent:
    kind: str  # 'created' | 'completed'
    row: dict[str, Any]
    plan: dict[str, Any] | None = None  # {plan, json_plan, operator_summaries} when stored
    meta: dict[str, Any] = field(default_factory=dict)


def _setting(settings: Any, name: str, default: Any) -> Any:
    return getattr(settings, name, default) if settings is not None else default


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _int(v: Any) -> int | None:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _uniq(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def parse_output_table(sql: str | None, catalog: str | None, schema: str | None) -> str | None:
    """Target table of a write statement parsed with sqlglot (trino dialect), qualified by
    the event's catalog/schema. Returns None when nothing sensible can be extracted."""
    if not sql:
        return None
    try:
        import sqlglot
        from sqlglot import exp

        tree = sqlglot.parse_one(sql, read="trino")
    except Exception:
        return None
    target: Any = None
    if isinstance(tree, (exp.Insert, exp.Merge, exp.Update, exp.Delete)):
        target = tree.this
    elif isinstance(tree, exp.Create) and str(tree.args.get("kind") or "").upper() == "TABLE":
        target = tree.this
    if isinstance(target, exp.Schema):  # INSERT INTO t (cols) / CREATE TABLE t (cols)
        target = target.this
    if not isinstance(target, exp.Table) or not target.name:
        return None
    cat = target.catalog or catalog
    sch = target.db or schema
    name = strip_meta(target.name)[0]
    if not cat or not sch:
        return None
    return fqn(cat, sch, name)


def _map_io(io: dict[str, Any] | None) -> tuple[list[str], str | None, Any, Any, Any]:
    """-> (input_tables, output_table, io_inputs, io_output, column_lineage)"""
    io = io or {}
    inputs_raw = io.get("inputs") or []
    input_tables: list[str] = []
    io_inputs: list[dict[str, Any]] = []
    for i in inputs_raw:
        base, kind = strip_meta(i.get("table") or "")
        f = fqn(i.get("catalogName"), i.get("schema"), base)
        input_tables.append(f)
        info = i.get("connectorInfo") or {}
        io_inputs.append(
            {
                "fqn": f,
                "meta_kind": kind,
                "catalogName": i.get("catalogName"),
                "schema": i.get("schema"),
                "table": i.get("table"),
                "columns": i.get("columns") or [],
                "snapshotId": info.get("snapshotId"),
                "physicalInputBytes": i.get("physicalInputBytes"),
                "physicalInputRows": i.get("physicalInputRows"),
                "totalRecords": info.get("totalRecords"),
            }
        )
    out = io.get("output")
    output_table: str | None = None
    io_output: dict[str, Any] | None = None
    lineage: dict[str, Any] | None = None
    if out:
        base, _ = strip_meta(out.get("table") or "")
        output_table = fqn(out.get("catalogName"), out.get("schema"), base)
        cols = out.get("columns") or []
        io_output = {
            "fqn": output_table,
            "catalogName": out.get("catalogName"),
            "schema": out.get("schema"),
            "table": out.get("table"),
            "columns": cols,
        }
        lineage = {
            "output": output_table,
            "columns": [
                {
                    "column": c.get("columnName"),
                    "sources": [
                        {
                            "table": fqn(s.get("catalog"), s.get("schema"), strip_meta(s.get("table") or "")[0]),
                            "column": (s.get("columnName") or "").lower(),
                        }
                        for s in (c.get("sourceColumns") or [])
                    ],
                }
                for c in cols
            ],
        }
    return _uniq(input_tables), output_table, (io_inputs or None), io_output, lineage


def _json_or_none(text: Any) -> Any:
    if not text:
        return None
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text)
    except ValueError:
        return None


def _bounded(value: Any) -> Any:
    if value is None:
        return None
    return value if len(json.dumps(value)) <= MAX_PLAN_BYTES else None


def map_event(body: dict[str, Any], settings: Any = None, env_header: str | None = None) -> MappedEvent | None:
    """Map one payload. Returns None when the event must be dropped (ingest_drop_sources).

    `settings` is duck-typed (env, env_map, ingest_drop_sources, internal_sources, store_plans,
    store_plans_min_wall_s); missing attributes take the documented defaults.
    """
    md = body.get("metadata") or {}
    ctx = body.get("context") or {}
    stats = body.get("statistics")
    completed = stats is not None
    query_id = md.get("queryId")
    if not query_id:
        return None

    source = ctx.get("source")
    if source and source in parse_csv(_setting(settings, "ingest_drop_sources", "starkey-healthcheck")):
        return None
    internal_sources = parse_csv(_setting(settings, "internal_sources", "starkey-internal,starkey-healthcheck"))
    internal = bool(source) and (source in internal_sources or source.startswith("starkey-internal"))

    env_map = parse_env_map(_setting(settings, "env_map", "starkey_dev=dev,starkey_prod=prod"))
    env = env_header or env_map.get(ctx.get("environment") or "") or _setting(settings, "env", "dev")

    sql = md.get("query")
    query_type = ctx.get("queryType") or md.get("updateType")

    tables: list[str] = []
    meta_tables: list[str] = []
    for t in md.get("tables") or []:
        base, kind = strip_meta(t.get("table") or "")
        f = fqn(t.get("catalog"), t.get("schema"), base)
        tables.append(f)
        if kind:
            meta_tables.append(f"{f}${kind.lower()}")
    tables = _uniq(tables)
    meta_tables = _uniq(meta_tables)

    input_tables, output_table, io_inputs, io_output, lineage = _map_io(body.get("ioMetadata"))
    output_source = "io" if output_table else None
    if not output_table and query_type in WRITE_QUERY_TYPES:
        output_table = parse_output_table(sql, ctx.get("catalog"), ctx.get("schema"))
        output_source = "parsed" if output_table else None
    if lineage is None and body.get("selectColumnsLineageInfo"):
        lineage = {"select": body["selectColumnsLineageInfo"]}

    catalogs = _uniq(
        [t.split(".")[0] for t in tables + input_tables + ([output_table] if output_table else []) if "." in t]
    )

    rid = ctx.get("resourceGroupId")
    row: dict[str, Any] = {
        "query_id": query_id,
        "env": env,
        "internal": internal,
        "state": md.get("queryState") or ("QUEUED" if not completed else None),
        "query_type": query_type,
        "user_name": ctx.get("user"),
        "principal": ctx.get("principal"),
        "groups": list(ctx.get("groups") or []),
        "source": source,
        "client_tags": list(ctx.get("clientTags") or []),
        "client_info": ctx.get("clientInfo"),
        "user_agent": ctx.get("userAgent"),
        "remote_client_address": ctx.get("remoteClientAddress"),
        "resource_group": ".".join(rid) if isinstance(rid, list) else rid,
        "server_version": ctx.get("serverVersion"),
        "catalog": ctx.get("catalog"),
        "schema_name": ctx.get("schema"),
        "sql": sql,
        "fingerprint": fingerprint(sql) if sql else None,
        "plan_hash": plan_hash(md.get("jsonPlan")),
        "tables": tables,
        "meta_tables": meta_tables,
        "catalogs": catalogs,
        "input_tables": input_tables,
        "output_table": output_table,
        "output_table_source": output_source,
        "io_inputs": io_inputs,
        "io_output": io_output,
        "column_lineage": lineage,
        "create_time": parse_time(body.get("createTime")),
        "execution_start_time": parse_time(body.get("executionStartTime")),
        "end_time": parse_time(body.get("endTime")),
    }
    for col in (
        "queued_s", "analysis_s", "planning_s", "execution_s", "cpu_s", "wall_s", "scheduled_s",
        "physical_input_bytes", "physical_input_rows", "processed_input_bytes", "processed_input_rows",
        "output_bytes", "output_rows", "written_bytes", "written_rows", "peak_user_memory_bytes",
        "peak_total_memory_bytes", "cumulative_memory", "spilled_bytes", "completed_splits",
        "error_code", "error_type", "failure_message",
    ):
        row[col] = None
    if completed:
        s = stats or {}
        row.update(
            queued_s=_num(s.get("queuedTime")), analysis_s=_num(s.get("analysisTime")),
            planning_s=_num(s.get("planningTime")), execution_s=_num(s.get("executionTime")),
            cpu_s=_num(s.get("cpuTime")), wall_s=_num(s.get("wallTime")),
            scheduled_s=_num(s.get("scheduledTime")),
            physical_input_bytes=_int(s.get("physicalInputBytes")),
            physical_input_rows=_int(s.get("physicalInputRows")),
            processed_input_bytes=_int(s.get("processedInputBytes")),
            processed_input_rows=_int(s.get("processedInputRows")),
            output_bytes=_int(s.get("outputBytes")), output_rows=_int(s.get("outputRows")),
            written_bytes=_int(s.get("writtenBytes")), written_rows=_int(s.get("writtenRows")),
            peak_user_memory_bytes=_int(s.get("peakUserMemoryBytes")),
            peak_total_memory_bytes=_int(s.get("peakTaskTotalMemory")),
            cumulative_memory=_num(s.get("cumulativeMemory")), spilled_bytes=_int(s.get("spilledBytes")),
            completed_splits=_int(s.get("completedSplits")),
        )
        fi = body.get("failureInfo") or {}
        ec = fi.get("errorCode") or {}
        row.update(error_code=ec.get("name"), error_type=ec.get("type"), failure_message=fi.get("failureMessage"))

    plan: dict[str, Any] | None = None
    if completed and _setting(settings, "store_plans", True):
        wall = row.get("wall_s") or 0.0
        if wall >= float(_setting(settings, "store_plans_min_wall_s", 0.0)):
            text = md.get("plan")
            ops = [_json_or_none(o) for o in (stats or {}).get("operatorSummaries") or []]
            plan = {
                "plan": text[:MAX_PLAN_BYTES] if isinstance(text, str) else None,
                "json_plan": _bounded(_json_or_none(md.get("jsonPlan"))),
                "operator_summaries": _bounded([o for o in ops if o is not None] or None),
            }
            if not any(plan.values()):
                plan = None
    return MappedEvent(kind="completed" if completed else "created", row=row, plan=plan)
