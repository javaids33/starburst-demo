"""Direct connections and pushdown: how hard do JDBC catalogs lean on their source databases?

Per JDBC catalog (connector in JDBC_CONNECTORS, discovered from system.metadata.catalogs):
- pulled load: queries, rows and bytes read from the source, from query_events.io_inputs (physicalInputRows/Bytes
  of the inputs whose catalogName is the catalog), split by team and by client tool (query source);
- heaviest queries: the top N single executions by rows pulled; each is EXPLAINed (source console-internal) and the
  plan is analysed for pushdown. Results are cached by sha1(catalog, schema, sql) in memory and in
  connector_health_pushdown (best effort).
- suggestions: plain-language "protect the source" advice derived from the numbers and the pushdown verdicts.

Pushdown reading of a Trino text plan (analyze_plan, pure):
- filter  : `constraint on [cols]` in the scan's table handle, or a generated `Query[... WHERE ...]` = pushed;
            `ScanFilter[... filterPredicate = ...]` or a `Filter` node above the scan = residual (evaluated in Trino
            after the rows were pulled); both = partial; neither = none (dynamicFilters alone do not count).
- aggregation: `_pfgnrtd_` columns / `Query[SELECT ...]` handle = pushed; an `Aggregate` node above the scan = residual.
- limit   : `limit=` in the handle = pushed; a Limit/TopN node above the scan = residual.
- join    : a *Join node above a scan while the plan scans the catalog at least twice = join runs in Trino.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from console_api.core.context import Ctx
from console_api.core.tags import console_tags

log = logging.getLogger("console.connector_health.direct")

JDBC_CONNECTORS = frozenset(
    {
        "postgresql",
        "mysql",
        "mariadb",
        "sqlserver",
        "oracle",
        "redshift",
        "singlestore",
        "clickhouse",
        "snowflake",
        "ignite",
        "druid",
        "phoenix5",
        "vertica",
        "exasol",
    }
)
EXPLAIN_SOURCE = "console-internal"
EXPLAIN_TIMEOUT_S = 8.0
EXPLAIN_CONCURRENCY = 4
EXPLAINABLE_TYPES = frozenset({"SELECT", "INSERT", "MERGE", "UPDATE", "DELETE", "CREATE_TABLE_AS_SELECT"})
DEFAULT_TOP = 5
MAX_TOP = 25
SQL_MAX_CHARS = 4000
CATALOG_LIST_TTL_S = 60.0
CACHE_MAX = 2000

_TREE_CHARS = " │├└─"
_NODE_RE = re.compile(r"^(\w+)(?:\[|$)")
_SCAN_RE = re.compile(r"^\w*Scan\w*$")
_TABLE_RE = re.compile(r"table = ([^:\s\]]+):")

_mem_cache: OrderedDict[str, dict[str, Any]] = OrderedDict()
_catalog_cache: tuple[float, list[dict[str, str]]] | None = None


# ---------------------------------------------------------------- plan analysis (pure)


@dataclass
class _Node:
    idx: int
    name: str
    col: int
    line: str


def _nodes(plan: str) -> list[tuple[int, list[_Node]]]:
    """Split a text plan into fragments of node lines (property lines and tree decoration dropped)."""
    frags: list[tuple[int, list[_Node]]] = []
    cur: list[_Node] | None = None
    n = 0
    for raw in plan.splitlines():
        m = re.match(r"^Fragment (\d+)", raw)
        if m:
            cur = []
            frags.append((int(m.group(1)), cur))
            continue
        if cur is None:
            continue
        body = raw.lstrip(_TREE_CHARS)
        node = _NODE_RE.match(body)
        if node is None or body.startswith(("Layout:", "Estimates:", "Output layout", "Output partitioning")):
            continue
        cur.append(_Node(n, node.group(1), len(raw) - len(body), body))
        n += 1
    return frags


def analyze_plan(plan: str, catalog: str) -> dict[str, Any]:
    """Pushdown verdict for every scan of `catalog` in a Trino text EXPLAIN. Pure.

    Returns {catalog, scans: [{table, filter, aggregation, limit, join}], issues, status} where status is the first
    of unpushed_filter, unpushed_aggregation, unpushed_join, full_scan, else pushed (no scans -> no_scan).
    """
    cat = catalog.lower()
    raw_scans: list[tuple[_Node, list[_Node]]] = []
    for _fid, nodes in _nodes(plan):
        stack: list[_Node] = []
        for node in nodes:
            while stack and stack[-1].col >= node.col:
                stack.pop()
            if _SCAN_RE.match(node.name):
                m = _TABLE_RE.search(node.line)
                # `table = cat:catalog=cat table=TABLES ...` is the connector's own information_schema scan
                handle = node.line.split("table = ", 1)[1].split(":", 1)[1]
                if m and m.group(1).lower() == cat and not handle.startswith("catalog="):
                    raw_scans.append((node, list(stack)))
            stack.append(node)
    multi = len(raw_scans) >= 2
    scans: list[dict[str, Any]] = []
    for node, anc in raw_scans:
        line = node.line
        pushed_query = "Query[" in line
        pushed_where = pushed_query and " WHERE " in line
        constraint = "constraint on [" in line
        residual = ("Filter" in node.name and "filterPredicate" in line) or any(
            a.name in ("Filter", "FilterProject") for a in anc
        )
        pushed_filter = constraint or pushed_where
        if pushed_filter and residual:
            flt = "partial"
        elif pushed_filter:
            flt = "pushed"
        elif residual:
            flt = "residual"
        else:
            flt = "none"
        if "_pfgnrtd_" in line:
            agg = "pushed"
        elif any(a.name.startswith("Aggregate") for a in anc):
            agg = "residual"
        else:
            agg = "none"
        if " limit=" in line:
            lim = "pushed"
        elif any(a.name.startswith(("Limit", "TopN")) for a in anc):
            lim = "residual"
        else:
            lim = "none"
        join = multi and any(a.name.endswith("Join") for a in anc)
        tm = re.search(r"table = [^:\s]+:(.*?)(?: columns=\[| constraint on | limit=| sortOrder=|\]$)", line)
        table = (tm.group(1) if tm else "").strip()
        scans.append({"table": table[:160], "filter": flt, "aggregation": agg, "limit": lim, "join_in_trino": join})
    issues: list[str] = []
    if any(s["filter"] in ("residual", "partial") for s in scans):
        issues.append("unpushed_filter")
    if any(s["aggregation"] == "residual" for s in scans):
        issues.append("unpushed_aggregation")
    if any(s["join_in_trino"] for s in scans):
        issues.append("unpushed_join")
    if scans and all(s["filter"] == "none" and s["aggregation"] == "none" and s["limit"] != "pushed" for s in scans):
        issues.append("full_scan")
    status = issues[0] if issues else ("pushed" if scans else "no_scan")
    return {"catalog": cat, "scans": scans, "issues": issues, "status": status}


# ---------------------------------------------------------------- suggestions (pure)

STATUS_LABEL = {
    "unpushed_filter": "filter evaluated in Trino",
    "unpushed_aggregation": "aggregation evaluated in Trino",
    "unpushed_join": "join evaluated in Trino",
    "full_scan": "no predicate (full table read)",
    "pushed": "pushed down",
    "no_scan": "no scan of this catalog",
    "unavailable": "EXPLAIN unavailable",
}


def _fmt_rows(n: int) -> str:
    for div, suf in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if n >= div:
            return f"{n / div:.1f}{suf}"
    return str(int(n))


def suggest(
    catalog: str,
    totals: dict[str, Any],
    heavy: list[dict[str, Any]],
    teams: list[dict[str, Any]],
    tools: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Plain-language protect-the-source advice: [{kind, text}] ordered by importance."""
    out: list[dict[str, str]] = []
    judged = [h for h in heavy if (h.get("pushdown") or {}).get("status") not in (None, "unavailable", "no_scan")]
    by: dict[str, list[dict[str, Any]]] = {}
    for h in judged:
        for issue in h["pushdown"]["issues"] or []:
            by.setdefault(issue, []).append(h)

    def rows_of(items: list[dict[str, Any]]) -> int:
        return sum(int(i.get("shape_rows") or i.get("rows") or 0) for i in items)

    if hs := by.get("unpushed_filter"):
        out.append(
            {
                "kind": "unpushed_filter",
                "text": f"{len(hs)} of the {len(judged)} heaviest queries filter in Trino after pulling "
                f"{_fmt_rows(rows_of(hs))} rows from {catalog}. Compare bare columns to constants "
                "(no LOWER(col), CAST(col) or LIKE '%x%' on the column) so the predicate is sent to the source, "
                "and add a predicate on an indexed column.",
            }
        )
    if hs := by.get("full_scan"):
        out.append(
            {
                "kind": "full_scan",
                "text": f"{len(hs)} heavy query shape(s) read whole tables with no predicate "
                f"({_fmt_rows(rows_of(hs))} rows). "
                "Add a predicate on an indexed column or a LIMIT, or materialize the table into Iceberg and "
                "query the copy.",
            }
        )
    if hs := by.get("unpushed_aggregation"):
        out.append(
            {
                "kind": "unpushed_aggregation",
                "text": f"{len(hs)} heavy query shape(s) aggregate in Trino after pulling every row "
                f"({_fmt_rows(rows_of(hs))} rows). Pre-aggregate in a source view, or materialize into Iceberg "
                "so the roll-up runs on the lake instead of the source.",
            }
        )
    if hs := by.get("unpushed_join"):
        out.append(
            {
                "kind": "unpushed_join",
                "text": f"{len(hs)} heavy query shape(s) join tables of {catalog} inside Trino, "
                "so both sides are pulled in "
                "full. Join in the source with a view, or enable join pushdown for this catalog.",
            }
        )
    repeats = [h for h in heavy if int(h.get("repeats") or 1) >= 5]
    if repeats:
        top = max(repeats, key=lambda h: int(h["repeats"]))
        out.append(
            {
                "kind": "repeated",
                "text": f"The same query shape ran {top['repeats']} times in this window, pulling "
                f"{_fmt_rows(int(top.get('shape_rows') or top.get('rows') or 0))} rows in total. Materialize "
                "it into Iceberg (a managed materialized view) and refresh on a schedule.",
            }
        )
    total_rows = int(totals.get("rows") or 0)
    if teams and total_rows:
        lead = teams[0]
        share = int(lead["rows"]) / total_rows
        if share >= 0.6 and total_rows >= 1000:
            out.append(
                {
                    "kind": "team_dominant",
                    "text": f"Team {lead['team']} pulls {share:.0%} of the rows read from {catalog}. Put them in a "
                    "resource group with a concurrency and CPU cap so a burst cannot starve the source.",
                }
            )
    if tools and total_rows:
        lead = tools[0]
        share = int(lead["rows"]) / total_rows
        if share >= 0.8 and total_rows >= 1000 and str(lead["tool"]).lower() not in ("unknown", ""):
            out.append(
                {
                    "kind": "tool_dominant",
                    "text": f"{share:.0%} of the load comes from the client tool '{lead['tool']}'. Give that tool its "
                    "own resource group so its queue and limits are independent.",
                }
            )
    if not out:
        if int(totals.get("queries") or 0) == 0:
            out.append({"kind": "idle", "text": f"No queries pulled data from {catalog} in this window."})
        else:
            out.append(
                {
                    "kind": "ok",
                    "text": f"The heaviest queries on {catalog} push their filters and aggregations to the source. "
                    "Keep watching the rows pulled; add a resource-group cap if it grows.",
                }
            )
    return out


# ---------------------------------------------------------------- discovery


async def jdbc_catalogs(ctx: Ctx, *, force: bool = False) -> list[dict[str, str]]:
    """[{catalog, connector}] for every catalog whose connector is a JDBC type (cached 60 s)."""
    global _catalog_cache
    now = time.monotonic()
    if not force and _catalog_cache and now - _catalog_cache[0] < CATALOG_LIST_TTL_S:
        return _catalog_cache[1]
    if ctx.trino is None:
        return []
    res = await ctx.trino.execute(
        "SELECT catalog_name, connector_name FROM system.metadata.catalogs",
        source=EXPLAIN_SOURCE,
        client_tags=console_tags("connector_health", kind="discover_jdbc"),
        timeout_s=EXPLAIN_TIMEOUT_S,
    )
    if res.error is not None:
        raise RuntimeError(f"catalog discovery failed: {res.error.message}")
    items = sorted(
        (
            {"catalog": str(r[0]).lower(), "connector": str(r[1]).lower()}
            for r in res.rows
            if r and r[0] and str(r[1]).lower() in JDBC_CONNECTORS
        ),
        key=lambda x: x["catalog"],
    )
    _catalog_cache = (now, items)
    return items


# ---------------------------------------------------------------- EXPLAIN with cache


def plan_key(catalog: str, schema: str | None, sql: str) -> str:
    return hashlib.sha1(f"{catalog}\x00{schema or ''}\x00{sql}".encode()).hexdigest()


def _remember(key: str, value: dict[str, Any]) -> None:
    _mem_cache[key] = value
    _mem_cache.move_to_end(key)
    while len(_mem_cache) > CACHE_MAX:
        _mem_cache.popitem(last=False)


def explainable(row: dict[str, Any]) -> bool:
    sql = str(row.get("sql") or "").strip()
    if not sql or len(sql) >= SQL_MAX_CHARS:
        return False
    qt = str(row.get("query_type") or "").upper()
    return qt in EXPLAINABLE_TYPES or (not qt and sql[:6].lower() == "select") or (not qt and sql[:4].lower() == "with")


async def pushdown_for(
    ctx: Ctx,
    catalog: str,
    sql: str,
    session_catalog: str | None,
    schema: str | None,
    sem: asyncio.Semaphore | None = None,
) -> dict[str, Any]:
    """Cached EXPLAIN + analyze_plan. Never raises: failures give status 'unavailable' with the reason."""
    key = plan_key(catalog, f"{session_catalog or ''}.{schema or ''}", sql)
    if (hit := _mem_cache.get(key)) is not None:
        return {**hit, "cached": True}
    try:
        row = await ctx.db.fetchrow(
            "SELECT analysis, explained_at FROM connector_health_pushdown WHERE sql_hash = %s", key
        )
        if row and row.get("analysis"):
            val = {**row["analysis"], "explained_at": row["explained_at"].isoformat()}
            _remember(key, val)
            return {**val, "cached": True}
    except Exception:
        log.debug("pushdown cache read failed", exc_info=True)
    if ctx.trino is None:
        return {"status": "unavailable", "issues": [], "scans": [], "error": "trino client unavailable"}
    try:
        async with sem or asyncio.Semaphore(1):
            res = await asyncio.wait_for(
                ctx.trino.execute(
                    f"EXPLAIN {sql}",
                    source=EXPLAIN_SOURCE,
                    catalog=session_catalog,
                    schema=schema,
                    client_tags=console_tags("connector_health", kind="pushdown_explain"),
                    timeout_s=EXPLAIN_TIMEOUT_S,
                ),
                EXPLAIN_TIMEOUT_S + 2,
            )
    except Exception as e:
        return {"status": "unavailable", "issues": [], "scans": [], "error": (str(e) or type(e).__name__)[:300]}
    if res.error is not None:
        # a transient failure is not cached: the table may have been dropped, or the user lacked access
        return {"status": "unavailable", "issues": [], "scans": [], "error": res.error.message[:300]}
    plan = "\n".join(str(r[0]) for r in res.rows if r)
    analysis = analyze_plan(plan, catalog)
    analysis["explained_at"] = datetime.now(UTC).isoformat()
    _remember(key, analysis)
    try:
        from psycopg.types.json import Jsonb

        await ctx.db.execute(
            "INSERT INTO connector_health_pushdown (sql_hash, catalog, analysis) VALUES (%s, %s, %s) "
            "ON CONFLICT (sql_hash) DO NOTHING",
            key,
            catalog,
            Jsonb({k: v for k, v in analysis.items() if k != "explained_at"}),
        )
    except Exception:
        log.debug("pushdown cache write failed", exc_info=True)
    return analysis


# ---------------------------------------------------------------- load aggregation


_INPUTS_CTE = (
    "WITH x AS (SELECT e.query_id, e.user_name, e.source, e.user_agent, e.client_tags, e.client_info, e.groups, "
    "e.end_time, e.sql, e.query_type, e.fingerprint, e.catalog AS session_catalog, e.schema_name, e.wall_s, "
    "e.output_rows, lower(i->>'catalogName') AS cat, "
    "COALESCE((i->>'physicalInputRows')::bigint, 0) AS rows, COALESCE((i->>'physicalInputBytes')::bigint, 0) AS bytes "
    "FROM query_events_completed e CROSS JOIN LATERAL jsonb_array_elements(COALESCE(e.io_inputs, '[]'::jsonb)) i "
    "WHERE NOT e.internal AND e.end_time >= %s AND lower(i->>'catalogName') = ANY(%s)) "
)


def tool_of(source: str | None, user_agent: str | None) -> str:
    s = (source or "").strip()
    if s:
        return s
    ua = (user_agent or "").strip()
    return ua.split("/")[0][:60] if ua else "unknown"


async def _team_resolver(ctx: Ctx) -> Any:
    svc = ctx.registry.get("service", "teams")
    if svc is None:
        return lambda **_: "Unassigned"
    try:
        from console_api.features.teams.resolution import resolve

        state = await svc.load_state()
    except Exception:
        log.debug("team state unavailable", exc_info=True)
        return lambda **_: "Unassigned"
    return lambda **kw: resolve(state, **kw)


def fold_load(rows: list[dict[str, Any]], resolve_team: Any) -> dict[str, dict[str, Any]]:
    """Fold per-(catalog,user,source,tags) group rows into {catalog: {teams, tools, users}} (rows/bytes/queries)."""
    out: dict[str, dict[str, dict[str, dict[str, int]]]] = {}
    for r in rows:
        team = resolve_team(
            user=r.get("user_name") or "",
            groups=list(r.get("groups") or []),
            client_tags=list(r.get("client_tags") or []),
            source=r.get("source"),
            catalog=r["cat"],
            client_info=r.get("client_info"),
        )
        slot = out.setdefault(r["cat"], {"teams": {}, "tools": {}, "users": {}})
        for kind, key in (
            ("teams", team),
            ("tools", tool_of(r.get("source"), r.get("user_agent"))),
            ("users", r.get("user_name") or "unknown"),
        ):
            a = slot[kind].setdefault(key, {"queries": 0, "rows": 0, "bytes": 0})
            a["queries"] += int(r["queries"])
            a["rows"] += int(r["rows"])
            a["bytes"] += int(r["bytes"])
    shaped: dict[str, dict[str, Any]] = {}
    for cat, slot in out.items():
        shaped[cat] = {
            kind: sorted(
                ({label: k, **v} for k, v in slot[kind].items()),
                key=lambda d: (-d["rows"], -d["queries"], str(d[label])),
            )
            for kind, label in (("teams", "team"), ("tools", "tool"), ("users", "user"))
        }
    return shaped


async def load_rows(db: Any, cats: list[str], since: datetime, top: int) -> dict[str, Any]:
    totals = await db.fetch(
        _INPUTS_CTE + "SELECT cat, count(DISTINCT query_id) AS queries, sum(rows) AS rows, sum(bytes) AS bytes "
        "FROM x GROUP BY cat",
        since,
        cats,
    )
    groups = await db.fetch(
        _INPUTS_CTE + "SELECT cat, user_name, source, user_agent, client_tags, client_info, groups, "
        "count(DISTINCT query_id) AS queries, sum(rows) AS rows, sum(bytes) AS bytes "
        "FROM x GROUP BY cat, user_name, source, user_agent, client_tags, client_info, groups",
        since,
        cats,
    )
    heavy = await db.fetch(
        _INPUTS_CTE + ", per_q AS (SELECT cat, query_id, max(user_name) AS user_name, max(source) AS source, "
        "max(user_agent) AS user_agent, client_tags, groups, max(client_info) AS client_info, "
        "max(sql) AS sql, max(query_type) AS query_type, "
        "max(fingerprint) AS fingerprint, "
        "max(session_catalog) AS session_catalog, max(schema_name) AS schema_name, max(wall_s) AS wall_s, "
        "max(output_rows) AS output_rows, max(end_time) AS end_time, sum(rows) AS rows, sum(bytes) AS bytes "
        "FROM x WHERE (query_type IS NULL OR query_type = ANY(%s)) AND sql NOT ILIKE '%%information_schema%%' "
        "GROUP BY cat, query_id, client_tags, groups), "
        "shape AS (SELECT cat, fingerprint, count(*) AS repeats, sum(rows) AS shape_rows "
        "FROM per_q WHERE fingerprint IS NOT NULL GROUP BY cat, fingerprint), "
        "firsts AS (SELECT p.* FROM (SELECT q.*, row_number() OVER (PARTITION BY q.cat, "
        "COALESCE(q.fingerprint, q.query_id) ORDER BY q.rows DESC, q.query_id) AS k FROM per_q q) p WHERE p.k = 1), "
        "ranked AS (SELECT p.*, "
        "row_number() OVER (PARTITION BY p.cat ORDER BY p.rows DESC, p.bytes DESC, p.query_id) AS rn FROM firsts p) "
        "SELECT r.*, s.repeats, s.shape_rows FROM ranked r LEFT JOIN shape s "
        "ON s.cat = r.cat AND s.fingerprint = r.fingerprint WHERE r.rn <= %s ORDER BY r.cat, r.rn",
        since,
        cats,
        list(EXPLAINABLE_TYPES),
        top,
    )
    return {"totals": totals, "groups": groups, "heavy": heavy}


def _heavy_item(r: dict[str, Any]) -> dict[str, Any]:
    sql = str(r.get("sql") or "")
    return {
        "query_id": r["query_id"],
        "user": r.get("user_name"),
        "tool": tool_of(r.get("source"), r.get("user_agent")),
        "rows": int(r.get("rows") or 0),
        "bytes": int(r.get("bytes") or 0),
        "output_rows": int(r["output_rows"]) if r.get("output_rows") is not None else None,
        "wall_s": float(r["wall_s"]) if r.get("wall_s") is not None else None,
        "end_time": r["end_time"].isoformat() if r.get("end_time") else None,
        "query_type": r.get("query_type"),
        "sql": sql[:SQL_MAX_CHARS],
        "repeats": int(r.get("repeats") or 1),
        "shape_rows": int(r.get("shape_rows") or 0),
    }


async def overview(
    ctx: Ctx, minutes: int = 1440, top: int = DEFAULT_TOP, *, explain: bool = True, only: str | None = None
) -> dict[str, Any]:
    """{window_minutes, items:[per-catalog summary + teams + tools + heavy queries + suggestions]}."""
    top = max(1, min(int(top), MAX_TOP))
    cats = await jdbc_catalogs(ctx)
    if only:
        cats = [c for c in cats if c["catalog"] == only]
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    names = [c["catalog"] for c in cats]
    data = await load_rows(ctx.db, names, since, top) if names else {"totals": [], "groups": [], "heavy": []}
    resolve_team = await _team_resolver(ctx)
    load = fold_load(data["groups"], resolve_team)
    totals = {r["cat"]: r for r in data["totals"]}
    heavy_by: dict[str, list[dict[str, Any]]] = {}
    raw_heavy: dict[str, list[dict[str, Any]]] = {}
    for r in data["heavy"]:
        raw_heavy.setdefault(r["cat"], []).append(r)
        item = _heavy_item(r)
        item["team"] = resolve_team(
            user=r.get("user_name") or "",
            groups=list(r.get("groups") or []),
            client_tags=list(r.get("client_tags") or []),
            source=r.get("source"),
            catalog=r["cat"],
            client_info=r.get("client_info"),
        )
        heavy_by.setdefault(r["cat"], []).append(item)
    sem = asyncio.Semaphore(EXPLAIN_CONCURRENCY)

    async def attach(cat: str, item: dict[str, Any], raw: dict[str, Any]) -> None:
        if not explain:
            item["pushdown"] = None
        elif not explainable(raw):
            item["pushdown"] = {
                "status": "unavailable",
                "issues": [],
                "scans": [],
                "error": "not an explainable statement",
            }
        else:
            item["pushdown"] = await pushdown_for(
                ctx, cat, str(raw["sql"]), raw.get("session_catalog"), raw.get("schema_name"), sem
            )
        item["pushdown_label"] = STATUS_LABEL.get((item["pushdown"] or {}).get("status"), "not analysed")

    await asyncio.gather(
        *(attach(c, it, raw) for c in names for it, raw in zip(heavy_by.get(c, []), raw_heavy.get(c, []), strict=False))
    )
    items = []
    for c in cats:
        cat = c["catalog"]
        t = totals.get(cat) or {}
        tot = {k: int(t.get(k) or 0) for k in ("queries", "rows", "bytes")}
        slot = load.get(cat) or {"teams": [], "tools": [], "users": []}
        heavy = heavy_by.get(cat, [])
        tally: dict[str, int] = {}
        for h in heavy:
            st = (h["pushdown"] or {}).get("status") or "not_analysed"
            tally[st] = tally.get(st, 0) + 1
        items.append(
            {
                "catalog": cat,
                "connector": c["connector"],
                **tot,
                "teams": slot["teams"][:10],
                "tools": slot["tools"][:10],
                "users": slot["users"][:10],
                "heaviest": heavy,
                "pushdown_summary": {
                    "analysed": sum(v for k, v in tally.items() if k not in ("unavailable", "not_analysed", "no_scan")),
                    "by_status": tally,
                    "unpushed": sum(1 for h in heavy if (h["pushdown"] or {}).get("issues")),
                },
                "suggestions": suggest(cat, tot, heavy, slot["teams"], slot["tools"]),
            }
        )
    items.sort(key=lambda i: (-i["rows"], i["catalog"]))
    return {"window_minutes": minutes, "top": top, "items": items, "total": len(items)}
