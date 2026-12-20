# ruff: noqa: E501
"""query_events -> hourly rollups. `aggregate` is pure; `store` upserts additively inside one transaction.

Idempotency comes from the watermark (a batch is stored and the mark advanced only after a clean exit) plus the
transaction: a failed store rolls the whole batch back, so a retry cannot double count.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from . import client, hist, testdata

SKIP_CATALOGS = frozenset({"system", "jmx"})
DENIED_CODES = frozenset({"PERMISSION_DENIED", "ACCESS_DENIED"})
SYSTEM_ERROR_TYPES = frozenset({"INTERNAL_ERROR", "INSUFFICIENT_RESOURCES", "EXTERNAL"})
MEM_EVENT_MIN_BYTES = 256 * 1024 * 1024
SQL_SAMPLE_CHARS = 600


def hour_of(row: dict[str, Any]) -> datetime:
    ts = row.get("end_time") or row.get("create_time") or row.get("received_at") or datetime.now(UTC)
    ts = ts if ts.tzinfo else ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def norm_fqn(raw: str | None) -> str | None:
    if not raw or '"' in raw:
        return None
    parts = raw.strip().lower().split("$", 1)[0].split(".")
    if len(parts) != 3 or not all(parts) or parts[0] in SKIP_CATALOGS or parts[1] == "information_schema":
        return None
    return ".".join(parts)


def is_denied(row: dict[str, Any]) -> bool:
    msg = (row.get("failure_message") or "").lstrip().lower()
    return (row.get("error_code") or "") in DENIED_CODES or msg.startswith("access denied")


def classify(row: dict[str, Any]) -> str:
    """finished | canceled | denied | user_error | system_error (a failed query is one of the last three)."""
    code = row.get("error_code") or ""
    if code == "USER_CANCELED":
        return "canceled"
    failed = (row.get("state") or "") == "FAILED" or bool(code)
    if not failed:
        return "finished"
    if is_denied(row):
        return "denied"
    return "system_error" if (row.get("error_type") or "") in SYSTEM_ERROR_TYPES else "user_error"


def _f(v: Any) -> float:
    try:
        return float(v) if v is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _i(v: Any) -> int:
    return int(_f(v))


@dataclass
class Agg:
    hourly: dict[tuple, dict[str, Any]] = field(default_factory=dict)
    errors: dict[tuple, int] = field(default_factory=lambda: defaultdict(int))
    hist: dict[tuple, int] = field(default_factory=lambda: defaultdict(int))
    groups: dict[tuple, dict[str, float]] = field(default_factory=dict)
    tables: dict[tuple, dict[str, int]] = field(default_factory=dict)
    fps: dict[tuple, dict[str, Any]] = field(default_factory=dict)
    denials: list[dict[str, Any]] = field(default_factory=list)
    memory: list[dict[str, Any]] = field(default_factory=list)

    def empty(self) -> bool:
        return not (self.hourly or self.errors or self.denials)


ADD_COLS = ("queries", "finished", "failed", "canceled", "user_errors", "system_errors", "denied", "cpu_s", "wall_s",
            "queued_s", "analysis_s", "planning_s", "execution_s", "scan_bytes", "scan_rows", "out_rows",
            "written_bytes", "written_rows", "spill_events", "spilled_bytes")


def aggregate(rows: list[dict[str, Any]]) -> Agg:
    a = Agg()
    for r in rows:
        if r.get("internal"):  # console-made and cleaned-up test queries are not platform traffic
            continue
        hr = hour_of(r)
        user = (r.get("user_name") or "unknown").lower()
        tool = client.tool_of(r.get("source"), r.get("user_agent"))
        drv, ver = client.driver_of(r.get("user_agent"))
        rg = r.get("resource_group") or ""
        kind = classify(r)
        key = (hr, user, tool, drv, ver, rg)
        h = a.hourly.get(key)
        if h is None:
            h = a.hourly[key] = dict.fromkeys(ADD_COLS, 0)
            h["peak_mem_max"] = 0
        h["queries"] += 1
        if kind == "finished":
            h["finished"] += 1
        elif kind == "canceled":
            h["canceled"] += 1
        else:
            h["failed"] += 1
            h["denied" if kind == "denied" else "user_errors" if kind == "user_error" else "system_errors"] += 1
        if kind != "finished":
            ek = (hr, r.get("error_code") or "UNKNOWN", r.get("error_type") or "")
            a.errors[ek] += 1
        cpu, wall = _f(r.get("cpu_s")), _f(r.get("wall_s"))
        queued, planning = _f(r.get("queued_s")), _f(r.get("planning_s"))
        execution = _f(r.get("execution_s"))
        h["cpu_s"] += cpu
        h["wall_s"] += wall
        h["queued_s"] += queued
        h["analysis_s"] += _f(r.get("analysis_s"))
        h["planning_s"] += planning
        h["execution_s"] += execution
        h["scan_bytes"] += _i(r.get("physical_input_bytes"))
        h["scan_rows"] += _i(r.get("physical_input_rows"))
        h["out_rows"] += _i(r.get("output_rows"))
        h["written_bytes"] += _i(r.get("written_bytes"))
        h["written_rows"] += _i(r.get("written_rows"))
        spilled = _i(r.get("spilled_bytes"))
        if spilled > 0:
            h["spill_events"] += 1
            h["spilled_bytes"] += spilled
        peak = _i(r.get("peak_total_memory_bytes") or r.get("peak_user_memory_bytes"))
        h["peak_mem_max"] = max(h["peak_mem_max"], peak)
        for metric, v in (("queue", queued), ("planning", planning), ("execution", execution)):
            a.hist[(hr, metric, hist.bucket_of(v))] += 1
        for g in r.get("groups") or []:
            gg = a.groups.setdefault((hr, str(g).lower()), {"queries": 0, "cpu_s": 0.0, "scan_bytes": 0})
            gg["queries"] += 1
            gg["cpu_s"] += cpu
            gg["scan_bytes"] += _i(r.get("physical_input_bytes"))
        touched = {t for t in (norm_fqn(x) for x in (r.get("tables") or r.get("input_tables") or [])) if t}
        for t in touched:
            tt = a.tables.setdefault((hr, t, user), dict(reads=0, writes=0, written_bytes=0, written_rows=0))
            tt["reads"] += 1
        out = norm_fqn(r.get("output_table"))
        if out and kind == "finished":
            tt = a.tables.setdefault((hr, out, user), dict(reads=0, writes=0, written_bytes=0, written_rows=0))
            tt["writes"] += 1
            tt["written_bytes"] += _i(r.get("written_bytes"))
            tt["written_rows"] += _i(r.get("written_rows"))
        fp = r.get("fingerprint")
        if fp:
            day = hr.date()
            f = a.fps.setdefault((day, fp), dict(runs=0, cpu_s=0.0, wall_s=0.0, scan_bytes=0, users=set(), tools=set(),
                                                 tables=set(), sample_sql=(r.get("sql") or "")[:SQL_SAMPLE_CHARS]))
            f["runs"] += 1
            f["cpu_s"] += cpu
            f["wall_s"] += wall
            f["scan_bytes"] += _i(r.get("physical_input_bytes"))
            f["users"].add(user)
            f["tools"].add(tool)
            f["tables"].update(touched)
        if kind == "denied":
            a.denials.append(dict(query_id=r.get("query_id"), ts=r.get("end_time") or hr, user_name=user,
                                  error_code=r.get("error_code"), fingerprint=fp, tables=sorted(touched),
                                  message=(r.get("failure_message") or "")[:300]))
        if peak >= MEM_EVENT_MIN_BYTES or spilled > 0:
            a.memory.append(dict(query_id=r.get("query_id"), ts=r.get("end_time") or hr, user_name=user, tool=tool,
                                 peak_mem=peak, spilled_bytes=spilled, wall_s=wall,
                                 sample_sql=(r.get("sql") or "")[:SQL_SAMPLE_CHARS]))
    return a


def aggregate_internal(rows: list[dict[str, Any]]) -> dict[tuple, dict[str, float]]:
    out: dict[tuple, dict[str, float]] = {}
    for r in rows:
        # cleanup_test_data.py marks test queries internal: they are not console-internal load either
        if not r.get("internal") or testdata.is_test_user(r.get("user_name")) or testdata.is_test_source(r.get("source")):
            continue
        feat = next((t[8:] for t in (r.get("client_tags") or []) if t.startswith("feature:")), None)
        k = (hour_of(r), feat or (r.get("source") or "console-internal").lower())
        o = out.setdefault(k, {"queries": 0, "failed": 0, "wall_s": 0.0})
        o["queries"] += 1
        o["failed"] += 1 if classify(r) not in ("finished", "canceled") else 0
        o["wall_s"] += _f(r.get("wall_s"))
    return out


def additive_upsert(table: str, keys: tuple[str, ...], adds: tuple[str, ...], maxes: tuple[str, ...] = ()) -> str:
    cols = (*keys, *adds, *maxes)
    sets = [f"{c} = {table}.{c} + EXCLUDED.{c}" for c in adds] + [f"{c} = GREATEST({table}.{c}, EXCLUDED.{c})" for c in maxes]
    return (f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
            f"ON CONFLICT ({', '.join(keys)}) DO UPDATE SET {', '.join(sets)}")


HOURLY_SQL = additive_upsert("platform_metrics_hourly", ("hour", "user_name", "tool", "driver", "driver_version", "resource_group"),
                             ADD_COLS, ("peak_mem_max",))
ERRORS_SQL = additive_upsert("platform_metrics_errors", ("hour", "error_code", "error_type"), ("n",))
HIST_SQL = additive_upsert("platform_metrics_hist", ("hour", "metric", "bucket"), ("n",))
GROUPS_SQL = additive_upsert("platform_metrics_groups", ("hour", "grp"), ("queries", "cpu_s", "scan_bytes"))
TABLES_SQL = additive_upsert("platform_metrics_tables", ("hour", "fqn", "user_name"),
                             ("reads", "writes", "written_bytes", "written_rows"))
INTERNAL_SQL = additive_upsert("platform_metrics_internal", ("hour", "source"), ("queries", "failed", "wall_s"))
FP_SQL = (
    "INSERT INTO platform_metrics_fingerprints (day, fingerprint, runs, cpu_s, wall_s, scan_bytes, users, tools, tables, sample_sql) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (day, fingerprint) DO UPDATE SET "
    "runs = platform_metrics_fingerprints.runs + EXCLUDED.runs, cpu_s = platform_metrics_fingerprints.cpu_s + EXCLUDED.cpu_s, "
    "wall_s = platform_metrics_fingerprints.wall_s + EXCLUDED.wall_s, "
    "scan_bytes = platform_metrics_fingerprints.scan_bytes + EXCLUDED.scan_bytes, "
    "users = (ARRAY(SELECT DISTINCT u FROM unnest(platform_metrics_fingerprints.users || EXCLUDED.users) u))[1:50], "
    "tools = (ARRAY(SELECT DISTINCT u FROM unnest(platform_metrics_fingerprints.tools || EXCLUDED.tools) u))[1:20], "
    "tables = (ARRAY(SELECT DISTINCT u FROM unnest(platform_metrics_fingerprints.tables || EXCLUDED.tables) u))[1:30], "
    "sample_sql = COALESCE(platform_metrics_fingerprints.sample_sql, EXCLUDED.sample_sql)"
)
DENIAL_SQL = ("INSERT INTO platform_metrics_denials (query_id, ts, user_name, error_code, fingerprint, tables, message) "
              "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (query_id) DO NOTHING")
MEMORY_SQL = ("INSERT INTO platform_metrics_memory (query_id, ts, user_name, tool, peak_mem, spilled_bytes, wall_s, sample_sql) "
              "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (query_id) DO NOTHING")


async def store(db: Any, a: Agg) -> None:
    if a.empty():
        return
    async with db.transaction() as tx:
        await tx.executemany(HOURLY_SQL, [(*k, *(v[c] for c in ADD_COLS), v["peak_mem_max"]) for k, v in a.hourly.items()])
        await tx.executemany(ERRORS_SQL, [(*k, n) for k, n in a.errors.items()])
        await tx.executemany(HIST_SQL, [(*k, n) for k, n in a.hist.items()])
        await tx.executemany(GROUPS_SQL, [(*k, v["queries"], v["cpu_s"], v["scan_bytes"]) for k, v in a.groups.items()])
        await tx.executemany(TABLES_SQL, [(*k, v["reads"], v["writes"], v["written_bytes"], v["written_rows"])
                                          for k, v in a.tables.items()])
        await tx.executemany(FP_SQL, [(k[0], k[1], v["runs"], v["cpu_s"], v["wall_s"], v["scan_bytes"], sorted(v["users"]),
                                       sorted(v["tools"]), sorted(v["tables"]), v["sample_sql"]) for k, v in a.fps.items()])
        await tx.executemany(DENIAL_SQL, [(d["query_id"], d["ts"], d["user_name"], d["error_code"], d["fingerprint"],
                                           d["tables"], d["message"]) for d in a.denials])
        await tx.executemany(MEMORY_SQL, [(m["query_id"], m["ts"], m["user_name"], m["tool"], m["peak_mem"],
                                           m["spilled_bytes"], m["wall_s"], m["sample_sql"]) for m in a.memory])


async def store_internal(db: Any, agg: dict[tuple, dict[str, float]]) -> None:
    if agg:
        async with db.transaction() as tx:
            await tx.executemany(INTERNAL_SQL, [(*k, v["queries"], v["failed"], v["wall_s"]) for k, v in agg.items()])


def day_of(h: datetime) -> date:
    return h.date()
