"""30-day synthetic event backfill: builds Trino event pairs and POSTs them to the Trino Console API.

Pure generation (`generate`) is deterministic for a given (config, registry, seed, anchor), so
runs are reproducible; posting is idempotent on the API side (query_id is the key).
"""
from __future__ import annotations

import asyncio
import bisect
import hashlib
import json
import math
import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from events import make_trino_event
from trafficcfg import Identity, pick_identity

# fqns that exist in the seeded warehouse besides the graph registry
BASE_TABLES = {
    "iceberg.tpch_raw.orders": ["orderkey", "custkey", "orderstatus", "totalprice", "orderdate", "orderpriority"],
    "iceberg.tpch_raw.lineitem": ["orderkey", "partkey", "suppkey", "quantity", "extendedprice", "discount", "shipdate", "returnflag", "linestatus"],
    "iceberg.tpch_raw.customer": ["custkey", "name", "nationkey", "mktsegment", "acctbal"],
    "iceberg.tpch_raw.part": ["partkey", "name", "size", "retailprice"],
    "iceberg.tpch_raw.partsupp": ["partkey", "suppkey", "availqty", "supplycost"],
    "iceberg.tpch_raw.supplier": ["suppkey", "name", "nationkey"],
    "iceberg.tpch_raw.nation": ["nationkey", "name", "regionkey"],
    "iceberg.tpch_raw.region": ["regionkey", "name"],
    "iceberg.tpcds_raw.store_sales": ["ss_sold_date_sk", "ss_item_sk", "ss_store_sk", "ss_net_paid", "ss_quantity"],
    "iceberg.tpcds_raw.item": ["i_item_sk", "i_category", "i_brand", "i_current_price"],
    "iceberg.tpcds_raw.date_dim": ["d_date_sk", "d_year", "d_moy", "d_date"],
}

MART_COLUMNS: dict[str, list[tuple[str, list[tuple[str, str]]]]] = {
    "iceberg.marts.mart_daily_revenue__v1": [
        ("order_date", [("iceberg.tpch_raw.orders", "orderdate")]),
        ("revenue", [("iceberg.tpch_raw.lineitem", "extendedprice"), ("iceberg.tpch_raw.lineitem", "discount")]),
    ],
    "iceberg.marts.mart_customer_ltv__v1": [
        ("customer_key", [("iceberg.tpch_raw.customer", "custkey")]),
        ("lifetime_value", [("iceberg.tpch_raw.orders", "totalprice")]),
    ],
    "iceberg.marts.mart_supplier_perf__v1": [
        ("supplier_key", [("iceberg.tpch_raw.lineitem", "suppkey")]),
        ("net_revenue", [("iceberg.tpch_raw.lineitem", "extendedprice")]),
    ],
    "iceberg.marts.mart_slow__v1": [
        ("pair_value", [("iceberg.tpch_raw.lineitem", "extendedprice")]),
    ],
}

# hour-of-day activity weights (UTC): office-hours peak
HOUR_WEIGHTS = [1, 1, 1, 1, 1, 2, 3, 6, 10, 14, 15, 14, 11, 13, 15, 14, 11, 8, 5, 3, 2, 2, 1, 1]

DAYS = 30
ANOMALY_CAUSES = ("queued_spike", "plan_flip", "input_growth", "slow_operator", "planning_spike", "slow_4x")


@dataclass
class Q:
    """One synthetic query before it is turned into created + completed events."""

    start: datetime
    wall: float
    who: Identity
    sql: str
    query_type: str = "SELECT"
    tables: list[str] = field(default_factory=list)
    inputs: list[tuple[Any, ...]] = field(default_factory=list)
    output: tuple[str, list[tuple[str, list[tuple[str, str]]]]] | None = None
    failure: tuple[str, str, str] | None = None
    cpu_ratio: float = 0.6
    stats: dict[str, Any] = field(default_factory=dict)
    json_plan: str | None = None
    scenario: str | None = None
    catalog: str | None = "iceberg"
    schema: str | None = "demo"

    @property
    def end(self) -> datetime:
        return self.start + timedelta(seconds=self.wall)


# ------------------------------------------------------------------ registry helpers

class Graph:
    def __init__(self, registry: list[dict[str, Any]]) -> None:
        self.by_fqn = {e["fqn"]: e for e in registry}
        self.registry = registry
        self.known: set[str] = set(BASE_TABLES)
        for e in registry:
            self.known.add(e["fqn"])
            if e.get("physical_fqn"):
                self.known.add(e["physical_fqn"])

    def leaves(self, fqn: str) -> list[str]:
        """Physical tables actually scanned when reading `fqn` (views expand, MVs stop at the table)."""
        e = self.by_fqn.get(fqn)
        if e is None:
            return [fqn]
        if e["kind"] == "mv":
            return [e["physical_fqn"]]
        out: list[str] = []
        for d in e["depends_on"]:
            for leaf in self.leaves(d):
                if leaf not in out:
                    out.append(leaf)
        return out

    def source_leaves(self, fqn: str) -> list[str]:
        """Leaves when (re)building `fqn` (MVs expand through their dependencies)."""
        e = self.by_fqn.get(fqn)
        out: list[str] = []
        for d in (e["depends_on"] if e else [fqn]):
            for leaf in self.leaves(d):
                if leaf not in out:
                    out.append(leaf)
        return out


def _h(text: str) -> int:
    return int(hashlib.sha1(text.encode()).hexdigest()[:12], 16)


class Snapshots:
    """Monotonic snapshot ids: base(table) + 7919 * (number of writes up to t)."""

    def __init__(self) -> None:
        self.writes: dict[str, list[datetime]] = {}

    def record_write(self, table: str, ts: datetime) -> None:
        bisect.insort(self.writes.setdefault(table, []), ts)

    def at(self, table: str, ts: datetime) -> int:
        n = bisect.bisect_right(self.writes.get(table, []), ts)
        return 4_000_000_000_000_000_000 + _h(table) % 10**12 * 1000 + 7919 * n


# ------------------------------------------------------------------ plan / operator helpers

def json_plan(shape: list[str]) -> str:
    """A linear plan tree Output -> shape[0] -> shape[1] ... (names are what plan_hash uses)."""
    def node(i: int, names: list[str]) -> dict[str, Any]:
        d: dict[str, Any] = {"id": str(i), "name": names[0], "descriptor": {}, "outputs": [], "details": [], "estimates": []}
        d["children"] = [node(i + 1, names[1:])] if len(names) > 1 else []
        return d
    return json.dumps({"0": node(0, ["Output", *shape])})


PLAN_A = ["Aggregate", "ScanFilterProject"]
PLAN_B = ["Aggregate", "Join", "ScanFilterProject"]


def operators(scan_wall_ms: float = 40.0, agg_wall_ms: float = 15.0) -> list[str]:
    def op(i: int, typ: str, wall_ms: float, rows: int) -> str:
        return json.dumps({
            "stageId": 1, "pipelineId": 0, "operatorId": i, "planNodeId": str(i + 1), "operatorType": typ,
            "totalDrivers": 4, "inputPositions": rows, "outputPositions": rows,
            "addInputWall": f"{wall_ms:.2f}ms", "addInputCpu": f"{wall_ms * 0.8:.2f}ms",
            "getOutputWall": f"{wall_ms * 0.5:.2f}ms", "getOutputCpu": f"{wall_ms * 0.4:.2f}ms",
        })
    return [op(0, "TableScanOperator", scan_wall_ms, 60175), op(1, "HashAggregationOperator", agg_wall_ms, 100)]


# ------------------------------------------------------------------ query shapes

def _noise(rng: random.Random, base: float, sigma: float = 0.35) -> float:
    return max(0.02, base * math.exp(rng.gauss(0, sigma)))


def _read(g: Graph, snaps: Snapshots, fqn: str, ts: datetime, cols: list[str] | None = None) -> tuple[list[str], list[tuple[Any, ...]]]:
    """(tables, inputs) for reading a registry object or base table."""
    leaves = g.leaves(fqn)
    inputs = [(leaf, cols or BASE_TABLES.get(leaf, ["c1", "c2"]), snaps.at(leaf, ts), 60175) for leaf in leaves]
    return [fqn], inputs


def make_normal(kind: str, rng: random.Random, who: Identity, ts: datetime, g: Graph, snaps: Snapshots) -> Q:
    if kind == "point":
        n = rng.randint(1, 60000)
        tables, inputs = _read(g, snaps, "iceberg.tpch_raw.orders", ts)
        return Q(ts, _noise(rng, 0.25), who, f"SELECT * FROM iceberg.tpch_raw.orders WHERE orderkey = {n}", tables=tables, inputs=inputs)
    if kind == "repeat":
        n = rng.randint(1, 1500)
        tables, inputs = _read(g, snaps, "iceberg.tpch_raw.orders", ts)
        return Q(ts, _noise(rng, 0.6), who,
                 f"SELECT count(*), sum(totalprice) FROM iceberg.tpch_raw.orders WHERE custkey = {n}", tables=tables, inputs=inputs)
    if kind == "agg":
        d = rng.randint(1, 28)
        tables, inputs = _read(g, snaps, "iceberg.tpch_raw.lineitem", ts)
        return Q(ts, _noise(rng, 4.0, 0.5), who,
                 "SELECT returnflag, linestatus, sum(quantity), avg(extendedprice) FROM iceberg.tpch_raw.lineitem "
                 f"WHERE shipdate <= DATE '1998-0{rng.randint(1, 9)}-{d:02d}' GROUP BY 1, 2", tables=tables, inputs=inputs,
                 stats={"operatorSummaries": operators(scan_wall_ms=_noise(rng, 900), agg_wall_ms=_noise(rng, 250))})
    if kind == "join":
        t1, i1 = _read(g, snaps, "iceberg.tpcds_raw.store_sales", ts)
        t2, i2 = _read(g, snaps, "iceberg.tpcds_raw.item", ts)
        t3, i3 = _read(g, snaps, "iceberg.tpcds_raw.date_dim", ts)
        y = rng.choice([1999, 2000, 2001, 2002])
        return Q(ts, _noise(rng, 6.0, 0.5), who,
                 "SELECT i.i_category, sum(s.ss_net_paid) FROM iceberg.tpcds_raw.store_sales s "
                 "JOIN iceberg.tpcds_raw.item i ON s.ss_item_sk = i.i_item_sk "
                 f"JOIN iceberg.tpcds_raw.date_dim d ON s.ss_sold_date_sk = d.d_date_sk WHERE d.d_year = {y} GROUP BY 1",
                 tables=t1 + t2 + t3, inputs=i1 + i2 + i3)
    if kind == "kpi":
        view = rng.choice([f for f in g.by_fqn if f.startswith("iceberg.kpi.")])
        tables, inputs = _read(g, snaps, view, ts)
        return Q(ts, _noise(rng, 1.8), who, f"SELECT * FROM {view}", tables=tables, inputs=inputs)
    if kind == "bad_column":
        n = rng.randint(1, 99)
        return Q(ts, _noise(rng, 0.08, 0.2), who, f"SELECT order_total_{n % 3} FROM iceberg.tpch_raw.orders LIMIT 10",
                 failure=("COLUMN_NOT_FOUND", "USER_ERROR", "line 1:8: Column 'order_total' cannot be resolved"))
    if kind == "missing_table":
        name = rng.choice(["orders_v2", "customers_old", "sales_summary"])
        return Q(ts, _noise(rng, 0.06, 0.2), who, f"SELECT count(*) FROM iceberg.tpch_raw.{name}",
                 failure=("TABLE_NOT_FOUND", "USER_ERROR", f"line 1:22: Table 'iceberg.tpch_raw.{name}' does not exist"))
    if kind == "timeout":
        tables, inputs = _read(g, snaps, "iceberg.tpch_raw.lineitem", ts)
        return Q(ts, 1.0, who,
                 "SELECT count(*) FROM iceberg.tpch_raw.lineitem a JOIN iceberg.tpch_raw.lineitem b ON a.partkey = b.partkey",
                 tables=tables, inputs=inputs,
                 failure=("EXCEEDED_TIME_LIMIT", "INSUFFICIENT_RESOURCES", "Query exceeded the maximum run time limit of 1.00s"))
    if kind == "slow_agg":
        tables, inputs = _read(g, snaps, "iceberg.tpch_raw.lineitem", ts)
        return Q(ts, _noise(rng, 3.0), who, "SELECT suppkey, sum(quantity) FROM iceberg.tpch_raw.lineitem "
                 f"WHERE orderkey < {rng.randint(1000, 9000)} GROUP BY 1",
                 tables=tables, inputs=inputs)
    raise ValueError(kind)


# ------------------------------------------------------------------ scheduled jobs

def _cron_hour_minute(cron: str | None) -> tuple[int, int, int | None]:
    """(hour, minute, weekday or None) from '0 2 * * *' / '0 4 * * 0'."""
    if not cron:
        return 2, 0, None
    p = cron.split()
    dow = None if p[4] == "*" else int(p[4])
    return int(p[1]), int(p[0]), dow


def refresh_times(g: Graph, start: datetime, end: datetime) -> dict[str, list[datetime]]:
    """Mart refresh instants over the window, from each mart's refresh_cron (default 02:00 daily)."""
    out: dict[str, list[datetime]] = {}
    for e in g.registry:
        if e["kind"] != "mv":
            continue
        hh, mm, dow = _cron_hour_minute(e.get("refresh_cron"))
        times = []
        day = start.replace(hour=0, minute=0, second=0, microsecond=0)
        while day <= end:
            t = day.replace(hour=hh, minute=mm)
            if start <= t <= end and (dow is None or (t.isoweekday() % 7) == dow):
                times.append(t)
            day += timedelta(days=1)
        out[e["physical_fqn"]] = times
    return out


def make_refresh(g: Graph, phys: str, ts: datetime, snaps: Snapshots, rng: random.Random) -> Q:
    e = next(x for x in g.registry if x.get("physical_fqn") == phys)
    who = Identity("dan.pipe", "data-eng", "dbt", "dbt", "marts_build")
    leaves = g.source_leaves(e["fqn"])
    inputs = [(lf, BASE_TABLES.get(lf, ["c1"]), snaps.at(lf, ts), 60175) for lf in leaves]
    wall = _noise(rng, 90.0 if e["name"] == "mart_slow" else 8.0, 0.2)
    return Q(ts, wall, who, f"CREATE OR REPLACE TABLE {phys} AS {' '.join(e['sql'].split())}", query_type="INSERT",
             tables=[lf for lf in leaves], inputs=inputs,
             output=(phys, MART_COLUMNS.get(phys, [("c", [(leaves[0], "key")])])),
             stats={"writtenRows": 6000, "writtenBytes": 120_000, "outputRows": 6000}, catalog="iceberg", schema="marts")


@dataclass
class Job:
    cause: str
    who: Identity
    hour: int
    minute: int
    sql: str
    table: str
    wall: float
    plan: list[str]
    last_n: int = 1  # number of final runs that carry the anomaly


JOBS: list[Job] = [
    Job("queued_spike", Identity("eve.etl", "data-eng", "airflow", "airflow", "anom_queue"), 9, 10,
        "SELECT count(*) FROM iceberg.tpch_raw.orders WHERE orderstatus = 'F' AND totalprice > 1000",
        "iceberg.tpch_raw.orders", 1.2, PLAN_A),
    Job("plan_flip", Identity("eve.etl", "data-eng", "airflow", "airflow", "anom_plan"), 10, 5,
        "SELECT o.orderpriority, count(*) FROM iceberg.tpch_raw.orders o JOIN iceberg.tpch_raw.customer c "
        "ON o.custkey = c.custkey GROUP BY 1", "iceberg.tpch_raw.orders", 2.5, PLAN_A, last_n=3),
    Job("input_growth", Identity("fin.fox", "finance", "tableau", "tableau", "anom_input"), 11, 20,
        "SELECT sum(extendedprice) FROM iceberg.tpch_raw.lineitem WHERE shipdate > DATE '1995-01-01'",
        "iceberg.tpch_raw.lineitem", 3.0, PLAN_A),
    Job("slow_operator", Identity("ana.lyst", "analytics", "superset", "superset", "anom_operator"), 12, 30,
        "SELECT suppkey, sum(quantity) FROM iceberg.tpch_raw.lineitem GROUP BY suppkey",
        "iceberg.tpch_raw.lineitem", 2.2, PLAN_A),
    Job("planning_spike", Identity("pat.prod", "product", "app-orders", "orders-svc", "anom_planning"), 14, 40,
        "SELECT count(*) FROM iceberg.tpch_raw.part WHERE size > 10", "iceberg.tpch_raw.part", 0.9, PLAN_A),
    Job("slow_4x", Identity("finn.dbt", "data-eng", "dbt", "dbt", "anom_slow4x"), 13, 15,
        "SELECT ps.suppkey, sum(ps.availqty) FROM iceberg.tpch_raw.partsupp ps GROUP BY 1",
        "iceberg.tpch_raw.partsupp", 2.0, PLAN_A, last_n=2),
]


def make_job_run(job: Job, ts: datetime, anomalous: bool, day_index: int, g: Graph, snaps: Snapshots, rng: random.Random) -> Q:
    wall = _noise(rng, job.wall, 0.08)
    inputs: list[tuple[Any, ...]] = [(job.table, BASE_TABLES[job.table], snaps.at(job.table, ts), 60000 + day_index * 120)]
    stats: dict[str, Any] = {"operatorSummaries": operators(wall * 600, wall * 150)}
    plan = job.plan
    scenario = None
    if job.cause == "plan_flip":
        tables = [job.table, "iceberg.tpch_raw.customer"]
        inputs.append(("iceberg.tpch_raw.customer", BASE_TABLES["iceberg.tpch_raw.customer"], snaps.at("iceberg.tpch_raw.customer", ts), 1500))
    else:
        tables = [job.table]
    if anomalous:
        scenario = job.cause
        if job.cause == "queued_spike":
            stats["queuedTime"] = 120.0
            wall += 120.0
        elif job.cause == "plan_flip":
            plan = PLAN_B
        elif job.cause == "input_growth":
            inputs = [(job.table, BASE_TABLES[job.table], inputs[0][2], int((60000 + day_index * 120) * 1.4))]
            wall *= 1.4
        elif job.cause == "slow_operator":
            stats["operatorSummaries"] = operators(scan_wall_ms=wall * 100, agg_wall_ms=wall * 1800)
            wall *= 2.6
        elif job.cause == "planning_spike":
            stats["planningTime"] = 30.0
            wall += 30.0
        elif job.cause == "slow_4x":
            wall *= 4.0
    return Q(ts, wall, job.who, job.sql, tables=tables, inputs=inputs, stats=stats, json_plan=json_plan(plan), scenario=scenario)


# ------------------------------------------------------------------ generation

def _query_id(ts: datetime, n: int, seed: int) -> str:
    return f"{ts:%Y%m%d_%H%M%S}_{n:05d}_b{seed % 1000:03d}"


def generate(cfg: dict[str, Any], registry: list[dict[str, Any]], seed: int, anchor: datetime,
             days: int = DAYS, density: float = 1.0) -> list[Q]:
    """All synthetic queries for [anchor - days, anchor], sorted by start time."""
    rng = random.Random(seed)
    g = Graph(registry)
    start = anchor - timedelta(days=days) + timedelta(hours=2)
    snaps = Snapshots()
    queries: list[Q] = []

    # mart refreshes first so every later read sees growing snapshot ids
    for phys, times in refresh_times(g, start, anchor - timedelta(minutes=5)).items():
        for t in times:
            snaps.record_write(phys, t)
    for phys, times in refresh_times(g, start, anchor - timedelta(minutes=5)).items():
        for t in times:
            queries.append(make_refresh(g, phys, t + timedelta(seconds=rng.randint(0, 59)), snaps, rng))

    # scheduled recurring fingerprints, one anomaly scenario each
    for job in JOBS:
        runs: list[datetime] = []
        day = start.replace(hour=0, minute=0, second=0, microsecond=0)
        while day <= anchor:
            t = day.replace(hour=job.hour, minute=job.minute) + timedelta(seconds=rng.randint(0, 40))
            if start <= t <= anchor - timedelta(minutes=5):
                runs.append(t)
            day += timedelta(days=1)
        for i, t in enumerate(runs):
            anomalous = i >= len(runs) - job.last_n
            queries.append(make_job_run(job, t, anomalous, i, g, snaps, rng))

    # ad-hoc diurnal traffic
    weights = cfg["weights"]
    kinds = [k for k in weights if k != "insert"]
    kw = [weights[k] for k in kinds]
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= anchor:
        weekday = day.isoweekday() <= 5
        n = int(rng.gauss(120 if weekday else 25, 10) * density)
        for _ in range(max(n, 0)):
            hour = rng.choices(range(24), weights=HOUR_WEIGHTS)[0]
            ts = day + timedelta(hours=hour, minutes=rng.randint(0, 59), seconds=rng.randint(0, 59))
            if ts < start or ts > anchor - timedelta(minutes=2):
                continue
            kind = rng.choices(kinds, weights=kw)[0]
            who = pick_identity(cfg, rng, kind)
            queries.append(make_normal(kind, rng, who, ts, g, snaps))
        day += timedelta(days=1)
    queries.sort(key=lambda q: (q.start, q.sql))
    return queries


def to_events(queries: list[Q], seed: int, environment: str = "console_dev") -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """[(created, completed)] event pairs in chronological order."""
    out = []
    for n, q in enumerate(queries):
        qid = _query_id(q.start, n, seed)
        common: dict[str, Any] = dict(
            query_id=qid, sql=q.sql, user=q.who.user, source=q.who.source, client_tags=q.who.tags,
            query_type=q.query_type, wall_s=q.wall, end_time=q.end, environment=environment,
            client_info=q.who.client_info, catalog=q.catalog, schema=q.schema, tables=q.tables,
        )
        created = make_trino_event(kind="created", **common)
        cpu = q.wall * q.cpu_ratio
        completed = make_trino_event(
            kind="completed", inputs=q.inputs, output=q.output, failure=q.failure, cpu_s=cpu,
            json_plan=q.json_plan, plan=q.json_plan and "Fragment 0 [SINGLE]\n    Output[]", **q.stats, **common,
        )
        out.append((created, completed))
    return out


async def post_events(api_url: str, pairs: list[tuple[dict[str, Any], dict[str, Any]]], concurrency: int = 8,
                      progress: bool = True) -> int:
    """POST created then completed for each pair; returns the number of failed POSTs."""
    import httpx

    url = api_url.rstrip("/") + "/api/v1/events/trino"
    failures = 0
    sem = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(timeout=30.0) as client:
        async def one(pair: tuple[dict[str, Any], dict[str, Any]]) -> None:
            nonlocal failures
            async with sem:
                for body in pair:
                    try:
                        r = await client.post(url, json=body)
                        if r.status_code >= 300:
                            failures += 1
                    except httpx.HTTPError:
                        failures += 1
        chunk = 200
        for i in range(0, len(pairs), chunk):
            await asyncio.gather(*(one(p) for p in pairs[i:i + chunk]))
            if progress:
                print(f"[backfill] posted {min(i + chunk, len(pairs))}/{len(pairs)} queries", flush=True)
    return failures


def parse_anchor(value: str | None) -> datetime:
    if value:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    return datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
