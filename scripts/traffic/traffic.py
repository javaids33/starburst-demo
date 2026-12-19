#!/usr/bin/env python3
# ruff: noqa: E402
"""Trino Console synthetic traffic: live Trino load, mart refreshes, scenarios and 30-day event backfill.

Usage (from the repo root; needs httpx + pyyaml):
    python scripts/traffic/traffic.py --duration 60 --qps 2 --seed 7        # live traffic
    python scripts/traffic/traffic.py refresh-marts [--once] [--interval 120]
    python scripts/traffic/traffic.py --scenario stale --duration 120       # marts stop refreshing
    python scripts/traffic/traffic.py --scenario break --duration 60        # seed_graph --break, then traffic
    python scripts/traffic/traffic.py --backfill 30d [--seed 42] [--anchor 2026-01-31T12:00:00Z] [--dry-run]
    python scripts/traffic/traffic.py --apply-teams                          # POST deploy/seed/teams.json to the API

Live queries go over the Trino HTTP protocol (localhost:8080) with the identity of a synthetic
team user (source, tags team:/app:/job:/prod, clientInfo JSON). Config: deploy/seed/traffic.yaml.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import json
import random
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))  # flat modules next to this file

import httpx

import backfill
from trafficcfg import (
    REPO_ROOT,
    TEAMS_PATH,
    Identity,
    load_config,
    load_registry,
    pick_identity,
    write_teams_json,
)

INTERNAL = Identity("seed", "platform", "console-internal", "console", "setup")
DBT = Identity("dan.pipe", "data-eng", "dbt", "dbt", "marts_refresh")


# ------------------------------------------------------------------ Trino HTTP client

class Result:
    def __init__(self, ok: bool, error: str | None, wall: float, rows: int = 0) -> None:
        self.ok, self.error, self.wall, self.rows = ok, error, wall, rows


async def run_sql(client: httpx.AsyncClient, who: Identity, sql: str, session: dict[str, str] | None = None) -> Result:
    """Run one statement to completion over the Trino statement protocol; never raises on query errors."""
    headers = {
        "X-Trino-User": who.user,
        "X-Trino-Source": who.source,
        "X-Trino-Client-Tags": ",".join(who.tags) if who.source != INTERNAL.source else "",
        "X-Trino-Client-Info": who.client_info,
        "X-Trino-Catalog": "iceberg",
        "X-Trino-Schema": "demo",
    }
    if session:
        headers["X-Trino-Session"] = ",".join(f"{k}={v}" for k, v in session.items())
    headers = {k: v for k, v in headers.items() if v}
    t0 = time.monotonic()
    rows = 0
    try:
        payload = (await client.post("/v1/statement", content=sql.encode(), headers=headers)).json()
        while True:
            if "error" in payload:
                return Result(False, payload["error"].get("errorName", "ERROR"), time.monotonic() - t0, rows)
            rows += len(payload.get("data") or [])
            nxt = payload.get("nextUri")
            if not nxt:
                return Result(True, None, time.monotonic() - t0, rows)
            payload = (await client.get(nxt, headers=headers)).json()
    except (httpx.HTTPError, ValueError) as exc:
        return Result(False, f"CLIENT_{type(exc).__name__}", time.monotonic() - t0, rows)


# ------------------------------------------------------------------ live query templates

def build_query(kind: str, rng: random.Random, scale: str, slow_p: float, who: Identity) -> tuple[str, dict[str, str] | None]:
    if kind == "point":
        return f"SELECT * FROM iceberg.tpch_raw.orders WHERE orderkey = {rng.randint(1, 60000)}", None
    if kind == "repeat":
        return f"SELECT count(*), sum(totalprice) FROM iceberg.tpch_raw.orders WHERE custkey = {rng.randint(1, 1500)}", None
    if kind == "agg":
        return (
            "SELECT returnflag, linestatus, sum(quantity), avg(extendedprice) "
            f"FROM tpch.{scale}.lineitem WHERE shipdate <= DATE '1998-0{rng.randint(1, 9)}-{rng.randint(1, 28):02d}' GROUP BY 1, 2"
        ), None
    if kind == "join":
        return (
            "SELECT i.i_category, sum(s.ss_net_paid) FROM iceberg.tpcds_raw.store_sales s "
            "JOIN iceberg.tpcds_raw.item i ON s.ss_item_sk = i.i_item_sk "
            "JOIN iceberg.tpcds_raw.date_dim d ON s.ss_sold_date_sk = d.d_date_sk "
            f"WHERE d.d_year = {rng.choice([1999, 2000, 2001, 2002])} GROUP BY 1"
        ), None
    if kind == "kpi":
        view = rng.choice(["kpi_revenue_by_region", "kpi_top_customers", "kpi_exec_summary"])
        return f"SELECT * FROM iceberg.kpi.{view}", None
    if kind == "insert":
        return (
            "INSERT INTO iceberg.scratch_traffic.events SELECT orderkey, "
            f"'{who.user}', current_timestamp(6), totalprice FROM tpch.tiny.orders WHERE orderkey < {rng.randint(50, 400)}"
        ), None
    if kind == "slow_agg":
        # one fingerprint; with probability slow_p the filter is dropped so it runs several times slower
        flt = "" if rng.random() < slow_p else f" WHERE orderkey < {rng.randint(20000, 60000)}"
        return f"SELECT suppkey, sum(quantity) FROM tpch.{scale}.lineitem{flt} GROUP BY 1", None
    if kind == "bad_column":
        return "SELECT order_total FROM iceberg.tpch_raw.orders LIMIT 10", None
    if kind == "missing_table":
        return f"SELECT count(*) FROM iceberg.tpch_raw.{rng.choice(['orders_v2', 'customers_old', 'sales_summary'])}", None
    if kind == "timeout":
        return (
            f"SELECT count(*) FROM tpch.{scale}.lineitem a JOIN tpch.{scale}.lineitem b ON a.partkey = b.partkey",
            {"query_max_run_time": "1s"},
        )
    raise ValueError(f"unknown template {kind}")


async def ensure_scratch(client: httpx.AsyncClient, schema: str) -> None:
    for sql in (
        f"CREATE SCHEMA IF NOT EXISTS {schema}",
        f"CREATE TABLE IF NOT EXISTS {schema}.events (id bigint, user_name varchar, ts timestamp(6), amount double)",
    ):
        res = await run_sql(client, INTERNAL, sql)
        if not res.ok:
            print(f"[traffic] scratch setup failed: {res.error}", file=sys.stderr)


async def refresh_marts(client: httpx.AsyncClient, cfg: dict[str, Any], registry: list[dict[str, Any]]) -> list[Result]:
    """Re-materialize each configured mart's physical table (CTAS replace) so freshness and lineage move."""
    by_fqn = {e["fqn"]: e for e in registry}
    results = []
    for mart in cfg["marts"]:
        e = by_fqn.get(mart)
        if not e or e["kind"] != "mv":
            continue
        sql = f"CREATE OR REPLACE TABLE {e['physical_fqn']} AS {e['sql']}"
        res = await run_sql(client, DBT, sql)
        print(f"[refresh] {e['physical_fqn']}: {'ok' if res.ok else res.error} ({res.wall:.1f}s)", flush=True)
        results.append(res)
    return results


async def run_live(cfg: dict[str, Any], registry: list[dict[str, Any]], *, duration: float, qps: float, seed: int,
                   burst: int, scale: str, scenario: str, max_inflight: int = 16) -> dict[str, Any]:
    rng = random.Random(seed)
    d = cfg["defaults"]
    weights = cfg["weights"]
    kinds, kw = list(weights), list(weights.values())
    stats: dict[str, collections.Counter[str]] = {k: collections.Counter() for k in ("user", "source", "kind", "error")}
    totals = {"sent": 0, "failed": 0}
    sem = asyncio.Semaphore(max_inflight)

    async with httpx.AsyncClient(base_url=cfg["trino_url"], timeout=300.0) as client:
        await ensure_scratch(client, cfg["scratch_schema"])

        async def one() -> None:
            kind = rng.choices(kinds, weights=kw)[0]
            who = pick_identity(cfg, rng, kind)
            sql, session = build_query(kind, rng, scale, d["slow_probability"], who)
            async with sem:
                res = await run_sql(client, who, sql, session)
            totals["sent"] += 1
            stats["user"][who.user] += 1
            stats["source"][who.source] += 1
            stats["kind"][kind] += 1
            if not res.ok:
                totals["failed"] += 1
                stats["error"][res.error or "ERROR"] += 1

        async def refresher() -> None:
            while True:
                await refresh_marts(client, cfg, registry)
                await asyncio.sleep(d["refresh_interval_s"])

        tasks: set[asyncio.Task[None]] = set()

        def spawn() -> None:
            t = asyncio.create_task(one())
            tasks.add(t)
            t.add_done_callback(tasks.discard)

        bg = asyncio.create_task(refresher()) if scenario != "stale" else None
        start = time.monotonic()
        burst_at = duration / 2
        burst_done = burst == 0
        while time.monotonic() - start < duration:
            if not burst_done and time.monotonic() - start >= burst_at:
                for _ in range(burst):
                    spawn()
                burst_done = True
            spawn()
            await asyncio.sleep(rng.expovariate(qps))
        if tasks:
            await asyncio.wait(tasks, timeout=120)
        if bg:
            bg.cancel()
    return {"sent": totals["sent"], "failed": totals["failed"], **{k: dict(v) for k, v in stats.items()}}


# ------------------------------------------------------------------ teams

def apply_teams(api_url: str, path: Path = TEAMS_PATH) -> int:
    """POST teams, members and client_info_group mappings; skip politely when `teams` is not installed."""
    data = json.loads(path.read_text(encoding="utf-8"))
    base = api_url.rstrip("/") + "/api/v1/teams"
    with httpx.Client(timeout=30.0) as c:
        r = c.get(f"{base}/teams")
        if r.status_code == 404:
            print("[teams] feature 'teams' is not installed; skipping --apply-teams")
            return 0
        existing = {t["name"]: t["id"] for t in (r.json().get("items") or [])}
        ids: dict[str, int] = dict(existing)
        for t in data["teams"]:
            if t["name"] not in ids:
                resp = c.post(f"{base}/teams", json=t)
                if resp.status_code >= 300:
                    print(f"[teams] create {t['name']} failed: {resp.status_code} {resp.text[:120]}", file=sys.stderr)
                    continue
                ids[t["name"]] = resp.json()["id"]
        have_map = {(m.get("team_id"), m.get("match_type"), m.get("pattern"))
                    for m in (c.get(f"{base}/mappings").json().get("items") or [])}
        for m in data["members"]:
            if m["team"] in ids:
                c.post(f"{base}/members", json={"team_id": ids[m["team"]], "user_name": m["user_name"], "role": m["role"]})
        for m in data["mappings"]:
            tid = ids.get(m["team"])
            if tid is not None and (tid, m["match_type"], m["pattern"]) not in have_map:
                c.post(f"{base}/mappings", json={"team_id": tid, "match_type": m["match_type"],
                                                 "pattern": m["pattern"], "priority": m["priority"]})
    print(f"[teams] applied {len(data['teams'])} teams, {len(data['members'])} members, {len(data['mappings'])} mappings")
    return 0


# ------------------------------------------------------------------ CLI

def parse_days(value: str) -> int:
    v = value.strip().lower()
    return int(v[:-1] if v.endswith("d") else v)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cfg = load_config()
    d = cfg["defaults"]
    p.add_argument("op", nargs="?", default="run", choices=["run", "refresh-marts"])
    p.add_argument("--duration", type=float, default=d["duration"], help="seconds of live traffic")
    p.add_argument("--qps", type=float, default=d["qps"])
    p.add_argument("--seed", type=int, default=d["seed"])
    p.add_argument("--burst", type=int, default=d["burst"], help="extra queries fired at once mid-run")
    p.add_argument("--scale", default=d["scale"], help="tpch scale schema for heavy queries (tiny, sf1, ...)")
    p.add_argument("--scenario", choices=["normal", "stale", "break"], default="normal")
    p.add_argument("--backfill", metavar="30d", help="POST synthetic events for the last N days")
    p.add_argument("--anchor", help="backfill end time (ISO); default now, rounded to the hour")
    p.add_argument("--density", type=float, default=1.0, help="backfill volume multiplier")
    p.add_argument("--dry-run", action="store_true", help="backfill: generate only, do not POST")
    p.add_argument("--apply-teams", action="store_true")
    p.add_argument("--once", action="store_true", help="refresh-marts: one pass")
    p.add_argument("--interval", type=float, default=d["refresh_interval_s"])
    args = p.parse_args(argv)
    registry = load_registry()

    if args.apply_teams or args.backfill:
        path = write_teams_json(cfg)
        print(f"[teams] wrote {path.relative_to(REPO_ROOT)}")
    if args.apply_teams:
        rc = apply_teams(cfg["api_url"])
        if not args.backfill:
            return rc
    if args.backfill:
        anchor = backfill.parse_anchor(args.anchor)
        queries = backfill.generate(cfg, registry, args.seed, anchor, parse_days(args.backfill), args.density)
        pairs = backfill.to_events(queries, args.seed)
        print(f"[backfill] {len(queries)} queries ({len(pairs) * 2} events), "
              f"{queries[0].start:%Y-%m-%d} .. {queries[-1].start:%Y-%m-%d}")
        if args.dry_run:
            return 0
        failures = asyncio.run(backfill.post_events(cfg["api_url"], pairs))
        print(f"[backfill] done, {failures} failed POSTs")
        return 1 if failures else 0

    if args.op == "refresh-marts":
        async def loop() -> None:
            async with httpx.AsyncClient(base_url=cfg["trino_url"], timeout=600.0) as client:
                while True:
                    await refresh_marts(client, cfg, registry)
                    if args.once:
                        return
                    await asyncio.sleep(args.interval)
        asyncio.run(loop())
        return 0

    if args.scenario == "break":
        subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "seed" / "seed_graph.py"), "--break"], check=True)
    summary = asyncio.run(run_live(cfg, registry, duration=args.duration, qps=args.qps, seed=args.seed,
                                   burst=args.burst, scale=args.scale, scenario=args.scenario))
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
