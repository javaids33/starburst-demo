"""S8.1 Embedded data pod for applications (Starkey sidecar) as seen from the Trino Console control plane.

The wishlist idea: a pod in the app's environment acting as a Starburst client that provides a scoped database,
where row filters / masks hold in the local copy, cache freshness is visible, and usage is audited.

The real sidecar (sidecar/, DuckDB) is covered by its own test suite and compose demo. Here a small stand-in pod
(an HTTP server inside this test process) speaks the same control-plane contract the sidecar uses:

  * loads its slice with the SELECT the policy compiler produced (so the filter and mask are what the pod serves),
  * registers + heartbeats with pod_registry (token auth), reporting the Iceberg snapshot it serves,
  * answers POST /query (the endpoint pod_parity_check calls), and
  * posts audit batches to pod_audit_ingest.

Everything else is the real control plane on the live stack: config builder, policy compiler, registry, freshness
worker (30s), parity check (Trino FOR VERSION AS OF vs the pod) and audit summary.
"""

from __future__ import annotations

import json
import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
SCHEMA = "accept_s8_pod"
TABLE = "orders"
FQN = f"iceberg.{SCHEMA}.{TABLE}"
TENANT = "accept-s8"
# the API container reaches the test process through the Docker Desktop host alias
HOST_ALIAS = "host.docker.internal"


def _tolerant(fn):
    """Polling helper: a transient transport error (stale keep-alive, API restart) is just 'not yet'."""
    def call():
        try:
            return fn()
        except httpx.TransportError:
            return None
    return call


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("0.0.0.0", 0))
        return s.getsockname()[1]


def _seed_table(trino) -> None:
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    trino(
        f"CREATE OR REPLACE TABLE {FQN} AS SELECT * FROM (VALUES "
        "(1, 'EU', 'a@x.com', 10.0), (2, 'EU', 'b@x.com', 20.5), (3, 'US', 'c@x.com', 7.0), "
        "(4, 'APAC', 'd@x.com', 1.5)) t(id, region, email, amount)"
    )


def _rows(res: dict[str, Any]) -> list[dict[str, Any]]:
    names = [c["name"] for c in res["columns"]]
    return [dict(zip(names, r, strict=True)) for r in res["rows"]]


class StandInPod:
    """Minimal pod: in-memory rows of its governed slice, POST /query for aggregates and SELECT *."""

    def __init__(self, alias: str):
        self.alias = alias
        self.columns: list[str] = []
        self.rows: list[list[Any]] = []
        self.snapshot_id: int | None = None
        self.fudge_sum_of: str | None = None  # simulate a corrupted local copy
        self.port = _free_port()
        pod = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:  # silence
                pass

            def do_POST(self) -> None:  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                try:
                    out = pod.query(str(body.get("sql", "")))
                    code = 200
                except ValueError as e:
                    out, code = {"error": str(e)}, 400
                data = json.dumps(out).encode()
                self.send_response(code)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("0.0.0.0", self.port), H)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def endpoint(self) -> str:
        return f"http://{HOST_ALIAS}:{self.port}"

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def load(self, select_sql: str, trino, columns_hint: list[str] | None = None) -> None:
        res = trino(select_sql)
        self.columns = [c["name"] for c in res["columns"]]
        self.rows = [list(r) for r in res["rows"]]
        snap = trino(f'SELECT snapshot_id FROM iceberg.{SCHEMA}."{TABLE}$snapshots" ORDER BY committed_at DESC LIMIT 1')
        self.snapshot_id = int(snap["rows"][0][0])

    def query(self, sql: str) -> dict[str, Any]:
        s = " ".join(sql.split())
        if re.search(r"LIMIT 0$", s, re.I):
            return {"columns": self.columns, "rows": []}
        aggs = re.findall(r"\b(sum|min|max)\(\"?(\w+)\"?\)", s, re.I)
        if re.match(r"SELECT count\(\*\)", s, re.I):
            vals: list[Any] = [len(self.rows)]
            for fn, col in aggs:
                i = self.columns.index(col)
                xs = [float(r[i]) for r in self.rows if r[i] is not None]  # Trino sends decimals as strings
                v = {"sum": sum, "min": min, "max": max}[fn.lower()](xs) if xs else None
                if fn.lower() == "sum" and col == self.fudge_sum_of and v is not None:
                    v += 1
                vals.append(v)
            return {"columns": [f"_c{i}" for i in range(len(vals))], "rows": [vals]}
        if re.match(r"SELECT \* FROM", s, re.I):
            return {"columns": self.columns, "rows": self.rows}
        raise ValueError(f"stand-in pod cannot run: {s[:80]}")


def test_pod_config_builder_generates_valid_tenant_config(api, trino, evidence):
    ev = evidence("S8.1")
    _seed_table(trino)
    ev.step(f"seeded {FQN} (4 rows)")

    tables = [{"schema": SCHEMA, "table": TABLE, "alias": TABLE, "columns": ["id", "region", "amount"],
               "filter": "region = 'EU'"}]
    # default target: the real Starkey sidecar, configured through STARKEY_* settings (Helm config.<field>)
    sk = api.json_ok("POST", "/api/v1/pod_config_builder/generate", json={
        "tenant": TENANT, "refresh_seconds": 5, "format": "yaml", "tables": tables})
    skc = yaml.safe_load(sk["output"])["config"]
    src = (REPO / "sidecar/src/starkey/config.py").read_text("utf-8")
    fields = set(re.findall(r"^    (\w+): [^=\n]*= ?Field\(", src, re.M))  # the sidecar's Settings fields
    # console_url is read straight from STARKEY_CONSOLE_URL by the sidecar's console reporter, not a Settings field
    assert len(fields) > 20 and set(skc) <= fields | {"console_url"}, sorted(set(skc) - fields)
    pol = json.loads(skc["policy_tables"])[0]
    assert skc["tenant_id"] == TENANT and (pol["schema"], pol["table"]) == (SCHEMA, TABLE)
    assert pol["select"] == "id, region, amount" and pol["filter"] == "region = 'EU'"
    ev.step(f"starkey target: config keys {sorted(skc)}; policy_tables {skc['policy_tables']}")

    # demo target: the example duck-sidecar image's tenant YAML (sidecar/examples/iceberg-sidecar)
    gen = api.json_ok("POST", "/api/v1/pod_config_builder/generate", json={
        "tenant": TENANT, "refresh_seconds": 5, "format": "yaml", "target": "demo", "tables": tables})
    cfg = yaml.safe_load(gen["output"])
    ev.data("generated_yaml", gen["output"])
    sample = yaml.safe_load((REPO / "sidecar/examples/iceberg-sidecar/config/team-alpha.yaml").read_text("utf-8"))
    ev.step(f"generated keys {sorted(cfg)} vs sidecar example keys {sorted(sample)}")
    # the sidecar's config contract: every top-level key of the shipped example is present
    assert set(sample) <= set(cfg) | {"tenant"}, (sorted(sample), sorted(cfg))
    assert cfg["tenant"] == TENANT and cfg["refresh_interval_seconds"] == 5
    t = cfg["tables"][0]
    assert (t["namespace"], t["table"], t["as"]) == (SCHEMA, TABLE, TABLE)
    assert t["columns"] == ["id", "region", "amount"] and t["filter"] == "region = 'EU'"
    assert gen["size_estimate_bytes"] > 0

    for fmt in ("compose", "helm"):
        out = api.json_ok("POST", "/api/v1/pod_config_builder/generate", json={
            "tenant": TENANT, "format": fmt, "tables": [{"schema": SCHEMA, "table": TABLE}]})
        assert TENANT in out["output"] and SCHEMA in out["output"], fmt
        ev.step(f"{fmt} output generated ({len(out['output'])} chars)")

    bad = api.post("/api/v1/pod_config_builder/generate", json={
        "tenant": TENANT, "tables": [{"schema": SCHEMA, "table": TABLE, "columns": ["no_such_col"]}]})
    assert bad.status_code == 422 and "no_such_col" in bad.text, bad.text
    ev.step("unknown column is rejected with 422 naming the column")

    saved = api.json_ok("POST", "/api/v1/pod_config_builder/configs", json={"tenant": TENANT, "yaml": gen["output"]})
    listed = api.json_ok("GET", "/api/v1/pod_config_builder/configs")
    items = listed["items"] if isinstance(listed, dict) else listed
    assert any(i["id"] == saved["id"] and i["tenant"] == TENANT for i in items)
    ev.step(f"config saved as id {saved['id']} and listed")


def test_pod_policy_compiled_filter_and_mask_hold_in_local_copy(api, trino, evidence):
    ev = evidence("S8.1")
    _seed_table(trino)

    def put(row_filter: str, mask: dict[str, str]):
        return api.post("/api/v1/pod_policy_compiler/policies", json={
            "tenant": TENANT, "schema_name": SCHEMA, "table_name": TABLE, "row_filter_sql": row_filter,
            "mask_columns": mask})

    r = put("region = 'EU'", {"email": "to_hex(sha256(to_utf8(email)))"})
    assert r.status_code == 200, r.text
    comp = api.json_ok("POST", "/api/v1/pod_policy_compiler/compile", json={"tenant": TENANT})
    v1 = comp["policy_version"]
    sel = next(t["select_sql"] for t in comp["tables"] if t["table"] == TABLE)
    ev.step(f"compiled policy version {v1[:12]}: {sel}")
    local = _rows(trino(sel))
    ev.data("local_copy_rows", local)
    assert sorted(r["id"] for r in local) == [1, 2], local  # US/APAC rows never reach the pod
    assert all(r["region"] == "EU" for r in local)
    assert all(re.fullmatch(r"[0-9A-Fa-f]{64}", str(r["email"])) for r in local), "email must be masked"
    assert not any("@" in str(r["email"]) for r in local)

    # a looser policy changes the version (pods use it to know they must reload)
    assert put("region IN ('EU', 'US')", {"email": "to_hex(sha256(to_utf8(email)))"}).status_code == 200
    v2 = api.json_ok("POST", "/api/v1/pod_policy_compiler/compile", json={"tenant": TENANT})["policy_version"]
    assert v2 != v1
    ev.step(f"policy change moved version {v1[:8]} -> {v2[:8]}")

    # disallowed expressions are rejected at write time
    sub = put("id IN (SELECT id FROM iceberg.accept_s8_pod.orders)", {})
    assert sub.status_code == 422, sub.text
    fn = api.post("/api/v1/pod_policy_compiler/policies", json={
        "tenant": f"{TENANT}-x", "schema_name": SCHEMA, "table_name": TABLE, "row_filter_sql": "reverse(region) = 'x'"})
    assert fn.status_code == 422 and "reverse" in fn.text, fn.text
    ev.step("subquery and non-allowlisted function filters rejected with 422")

    # non-admins cannot edit policies
    denied = api.post("/api/v1/pod_policy_compiler/policies", user="accept_s8_nobody", json={
        "tenant": TENANT, "schema_name": SCHEMA, "table_name": TABLE, "row_filter_sql": "region = 'US'"})
    assert denied.status_code in (401, 403), denied.status_code
    # restore the strict policy for the lifecycle test
    assert put("region = 'EU'", {"email": "to_hex(sha256(to_utf8(email)))"}).status_code == 200


def test_pod_lifecycle_registry_freshness_parity_audit(api, trino, wait_until, evidence):
    ev = evidence("S8.1")
    _seed_table(trino)
    pol = api.json_ok("POST", "/api/v1/pod_policy_compiler/policies", json={
        "tenant": TENANT, "schema_name": SCHEMA, "table_name": TABLE, "row_filter_sql": "region = 'EU'",
        "mask_columns": {"email": "to_hex(sha256(to_utf8(email)))"}})
    comp = api.json_ok("POST", "/api/v1/pod_policy_compiler/compile", json={"tenant": TENANT})
    sel = next(t["select_sql"] for t in comp["tables"] if t["table"] == TABLE)

    pod = StandInPod(alias=TABLE)
    pod_id = None
    try:
        pod.load(sel, trino)
        assert len(pod.rows) == 2
        ev.step(f"stand-in pod on :{pod.port} loaded {len(pod.rows)} policy-filtered rows at snapshot {pod.snapshot_id}")

        # --- registry: register, token auth, heartbeat
        reg = api.json_ok("POST", "/api/v1/pod_registry/register", json={
            "tenant": TENANT, "name": "accept_s8_pod", "version": "stand-in", "endpoint": pod.endpoint,
            "heartbeat_interval_s": 15})
        pod_id, token = reg["pod_id"], reg["token"]
        hdr = {"Authorization": f"Bearer {token}"}
        table_report = {"schema": SCHEMA, "table": TABLE, "alias": TABLE, "row_filter": pol["row_filter_sql"],
                        "policy_version": comp["policy_version"], "served_snapshot_id": pod.snapshot_id,
                        "loaded_rows": len(pod.rows), "loaded_at": "2026-01-01T00:00:00Z"}
        for label, h in (("no token", {}), ("wrong token", {"Authorization": "Bearer nope"})):
            r = api.post(f"/api/v1/pod_registry/{pod_id}/heartbeat", json={"tables": [table_report]}, headers=h)
            assert r.status_code == 401, (label, r.status_code)
        ev.step("heartbeat without / with wrong token -> 401")
        hb = api.post(f"/api/v1/pod_registry/{pod_id}/heartbeat", headers=hdr,
                      json={"tables": [{**table_report, "loaded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}]})
        assert hb.status_code == 200, hb.text
        got = api.json_ok("GET", f"/api/v1/pod_registry/{pod_id}")
        ev.data("registry_pod", got)
        assert got["status"] == "online", got
        assert any(t["table_name" if "table_name" in t else "table"] == TABLE and
                   int(t["served_snapshot_id"]) == pod.snapshot_id for t in got["tables"]), got["tables"]
        fleet = api.json_ok("GET", "/api/v1/pod_registry")
        assert pod_id in {str(p["pod_id"]) for p in fleet["items"]}
        ev.step("pod is online in the fleet list with its served snapshot")

        # --- freshness: pod at head -> fresh/lag 0; new Iceberg commit without a reload -> lag 1 then lagging
        def cur():
            items = api.json_ok("GET", "/api/v1/pod_freshness/current", params={"pod_id": pod_id})["items"]
            return items[0] if items else None

        first = wait_until(_tolerant(cur), timeout=120, interval=3, desc="first freshness sample for the pod (30s worker)")
        assert first["lag_snapshots"] == 0 and first["state"] == "fresh", first
        ev.step(f"freshness at head: {first['state']} lag_snapshots={first['lag_snapshots']}")

        # pod answers app reads from the governed slice only (the user-visible promise of the pod)
        app_view = pod.query(f"SELECT * FROM {TABLE}")
        assert {r[app_view["columns"].index("region")] for r in app_view["rows"]} == {"EU"}

        trino(f"INSERT INTO {FQN} VALUES (5, 'EU', 'e@x.com', 4.0)")
        new_head = int(trino(f'SELECT snapshot_id FROM iceberg.{SCHEMA}."{TABLE}$snapshots" '
                             "ORDER BY committed_at DESC LIMIT 1")["rows"][0][0])
        assert new_head != pod.snapshot_id
        behind = wait_until(_tolerant(lambda: (lambda c: c if c and c["lag_snapshots"] == 1 else None)(cur())),
                            timeout=120, interval=3, desc="freshness to see the pod 1 snapshot behind")
        assert int(behind["head_snapshot_id"]) == new_head and int(behind["served_snapshot_id"]) == pod.snapshot_id
        ev.step(f"after an unreloaded commit: lag_snapshots=1 state={behind['state']}")
        lagging = wait_until(_tolerant(lambda: (lambda c: c if c and c["state"] in ("lagging", "stale") else None)(cur())),
                             timeout=180, interval=5, desc="state to turn lagging once lag_seconds passes the threshold")
        ev.step(f"state escalated to {lagging['state']} (lag_seconds={lagging['lag_seconds']})")
        hist = api.json_ok("GET", "/api/v1/pod_freshness/history", params={"pod_id": pod_id, "table": TABLE})["items"]
        assert [h["sampled_at"] for h in hist] == sorted(h["sampled_at"] for h in hist) and len(hist) >= 2

        # --- parity: pinned at the pod's (old) snapshot, so head having moved must NOT cause a diff
        run = api.json_ok("POST", "/api/v1/pod_parity_check/run", json={"pod_id": pod_id, "table": TABLE})
        ev.data("parity_ok", run)
        assert run["error"] is None, run
        assert run["ok"] is True and run["diffs"] == [], run
        assert int(run["snapshot_id"]) == pod.snapshot_id != new_head
        ev.step(f"parity vs Trino at pinned snapshot {run['snapshot_id']} (head is {new_head}): ok, no diffs")

        pod.fudge_sum_of = "amount"
        bad = api.json_ok("POST", "/api/v1/pod_parity_check/run", json={"pod_id": pod_id, "table": TABLE})
        assert bad["ok"] is False and any(d["metric"] == "sum" and d["column"] == "amount" for d in bad["diffs"]), bad
        ev.step(f"corrupted local copy detected: {bad['diffs']}")
        pod.fudge_sum_of = None
        runs = api.json_ok("GET", "/api/v1/pod_parity_check/runs", params={"pod_id": pod_id})["items"]
        assert [r["ok"] for r in runs[:2]] == [False, True]

        # --- pod reloads at the new head and heartbeats -> freshness recovers
        pod.load(sel, trino)
        assert pod.snapshot_id == new_head and len(pod.rows) == 3
        api.json_ok("POST", f"/api/v1/pod_registry/{pod_id}/heartbeat", headers=hdr, json={
            "tables": [{**table_report, "served_snapshot_id": pod.snapshot_id, "loaded_rows": len(pod.rows)}]})
        fresh = wait_until(_tolerant(lambda: (lambda c: c if c and c["lag_snapshots"] == 0 and c["state"] == "fresh" else None)(cur())),
                           timeout=120, interval=3, desc="freshness to report the reloaded pod fresh again")
        ev.step(f"after reload: {fresh['state']} lag_snapshots=0 at snapshot {fresh['served_snapshot_id']}")

        # --- audit: pod usage ingest + summary
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        events = [{"ts": now, "sql_hash": f"h{i}", "sql_text": f"SELECT * FROM {TABLE}", "engine": "duckdb", "duration_ms": d, "rows": 3, "snapshot_id": pod.snapshot_id,
                   "user_name": "app-svc"} for i, d in enumerate([5, 10, 15, 20, 100])]
        events.append({"ts": now, "sql_hash": "herr", "engine": "duckdb", "duration_ms": 1, "error": "boom", "user_name": "app-svc"})
        assert api.post("/api/v1/pod_audit_ingest/batch", json={"events": events},
                        headers={"Authorization": "Bearer wrong"}).status_code == 401
        ins = api.json_ok("POST", "/api/v1/pod_audit_ingest/batch", json={"events": events}, headers=hdr)
        assert ins["inserted"] == 6
        summ = api.json_ok("GET", "/api/v1/pod_audit_ingest/summary", params={"pod_id": pod_id})
        ev.data("audit_summary", summ)
        assert summ["total"] == 6 and summ["errors"] == 1 and summ["error_rate"] == pytest.approx(1 / 6, abs=1e-3)
        assert summ["engines"] == [{"engine": "duckdb", "count": 6}]
        assert summ["top_tables"] and summ["top_tables"][0]["count"] == 5 and TABLE in summ["top_tables"][0]["table"]
        assert 5 <= summ["p50_ms"] <= 20 and summ["p95_ms"] > summ["p50_ms"]
        ev.step(f"audit summary: total={summ['total']} p50={summ['p50_ms']}ms p95={summ['p95_ms']}ms error_rate={summ['error_rate']}")
    finally:
        pod.stop()
        if pod_id:
            api.delete(f"/api/v1/pod_registry/{pod_id}")


def test_pod_parity_unreachable_pod_is_an_error_row_not_a_500(api, trino, evidence):
    ev = evidence("S8.1")
    _seed_table(trino)
    snap = int(trino(f'SELECT snapshot_id FROM iceberg.{SCHEMA}."{TABLE}$snapshots" '
                     "ORDER BY committed_at DESC LIMIT 1")["rows"][0][0])
    reg = api.json_ok("POST", "/api/v1/pod_registry/register", json={
        "tenant": TENANT, "name": "accept_s8_dead_pod", "endpoint": f"http://{HOST_ALIAS}:1", "heartbeat_interval_s": 15})
    try:
        api.json_ok("POST", f"/api/v1/pod_registry/{reg['pod_id']}/heartbeat",
                    headers={"Authorization": f"Bearer {reg['token']}"},
                    json={"tables": [{"schema": SCHEMA, "table": TABLE, "served_snapshot_id": snap, "loaded_rows": 4}]})
        r = api.post("/api/v1/pod_parity_check/run", json={"pod_id": reg["pod_id"], "table": TABLE})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False and body["error"], body
        ev.step(f"unreachable pod -> stored error row: {body['error'][:120]}")
    finally:
        api.delete(f"/api/v1/pod_registry/{reg['pod_id']}")
