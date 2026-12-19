"""Wishlist section 5, Developer experience: live acceptance tests.

S5.1 query workshop to code   code snippets generated (by the real UI generators, run with vite-node) for a query that
                              just worked, then EXECUTED against the live stack: Python (trino.dbapi), curl via the
                              Trino REST protocol, curl via the Console API; dbt/JDBC/sidecar are checked structurally.
S5.2 smarter autocomplete     context-aware, popularity-ranked suggestions from /autocomplete/suggest, plus the
                              explorer search ranking by usage.
S5.3 personal query profile   a user's near-daily query is detected from real ingested query events and one call turns
                              it into a scheduled quality check that runs, fails and opens an incident.
S5.4 calendar for schedules   cron expansion, overlaps (conflicts), what's next, real past fire states, DST, the 413
                              cap and detected periodic jobs.

Objects are prefixed accept_s5_. Synthetic history (S5.3/S5.4) is posted through the real ingest endpoint
(POST /api/v1/events/trino) so everything downstream is the production path.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from croniter import croniter

from console_api.testing.events import make_trino_event

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
UI = REPO / "ui"
SCHEMA = "accept_s5"
HOT = f"iceberg.{SCHEMA}.accept_s5_hot"
COLD = f"iceberg.{SCHEMA}.accept_s5_cold"
SNIP = f"iceberg.{SCHEMA}.accept_s5_snippets"
SCRATCH = Path(tempfile.gettempdir()) / "trino-console-acceptance" / "s5"


# ------------------------------------------------------------------------------------------------ helpers
def _ensure_tables(trino) -> None:
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
    for fqn in (HOT, COLD):
        trino(f"CREATE TABLE IF NOT EXISTS {fqn} (id bigint, region varchar, amount double, note varchar)")
        if trino(f"SELECT count(*) FROM {fqn}")["rows"][0][0] == 0:
            trino(f"INSERT INTO {fqn} VALUES (1, 'EU', 10.5, 'a'), (2, 'US', 20.0, 'b'), (3, 'EU', 7.25, 'c')")
    trino(f"CREATE TABLE IF NOT EXISTS {SNIP} (id bigint, note varchar)")
    if trino(f"SELECT count(*) FROM {SNIP}")["rows"][0][0] == 0:
        trino(f"INSERT INTO {SNIP} VALUES (1, 'plain'), (2, 'it''s'), (3, 'say \"hi\"'), (4, 'it''s')")


def _post_event(api, **kw) -> str:
    qid = kw.pop("query_id", None) or f"acc5_{uuid.uuid4().hex[:16]}"
    body = make_trino_event("completed", query_id=qid, **kw)
    r = api.post("/api/v1/events/trino", json=body)
    assert r.status_code == 202, r.text
    return qid


def _names(res: dict) -> list[str]:
    return [c["name"] for c in res["columns"]]


# ================================================================================================ S5.1
def _generate_snippets(sql: str, host: str, port: int) -> dict:
    driver = SCRATCH / "driver" / "gen_snippets.ts"
    driver.parent.mkdir(parents=True, exist_ok=True)
    src = (UI / "src/features/code_snippets/generators.ts").as_posix()
    driver.write_text(
        f"import {{ GENERATORS }} from '{src}';\n"
        "const sql = (require('fs') as any).readFileSync(process.env.SNIP_SQL_FILE as string, 'utf8');\n"
        "const [host, port] = process.argv.slice(2);\n"
        "const out: Record<string, unknown> = {};\n"
        "for (const g of GENERATORS) out[g.id] = g.gen(sql, {host, port: Number(port), user: 'accept_s5_dev', "
        "catalog: 'iceberg', schema: SCHEMA_PLACEHOLDER, apiBase: 'http://localhost:8700'});\n"
        "console.log(JSON.stringify(out));\n".replace("SCHEMA_PLACEHOLDER", f"'{SCHEMA}'"),
        encoding="utf-8",
    )
    exe = UI / "node_modules" / ".bin" / ("vite-node.cmd" if os.name == "nt" else "vite-node")
    if not exe.exists():
        pytest.fail(f"ui dependencies missing: {exe} (run npm ci in ui/)")
    sqlfile = _write(SCRATCH / "driver" / "query.sql", sql)
    cp = subprocess.run([str(exe), str(driver), "--", host, str(port)], cwd=UI, capture_output=True, text=True,
                        encoding="utf-8", timeout=120, env={**os.environ, "SNIP_SQL_FILE": str(sqlfile)})
    assert cp.returncode == 0, cp.stderr[-800:]
    return json.loads(cp.stdout.strip().splitlines()[-1])


def _trino_lib() -> str | None:
    """Directory with the `trino` python client (pip --target, once); None when it cannot be installed."""
    target = SCRATCH / "pytrino"
    if (target / "trino").is_dir():
        return str(target)
    cp = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--target", str(target), "trino"],
                        capture_output=True, text=True, timeout=240)
    return str(target) if cp.returncode == 0 and (target / "trino").is_dir() else None


def _norm(sql: str) -> str:
    return sql.strip().rstrip(";").strip()


def test_query_to_code_snippets_run_live(api, trino, evidence):
    ev = evidence("S5.1")
    _ensure_tables(trino)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    sql = f"SELECT id, note FROM {SNIP} WHERE note <> 'zz\"q' AND id > 0 ORDER BY id"
    first = trino(sql, user="accept_s5_dev", source="console-acceptance")
    expected = [[int(i), n] for i, n in first["rows"]]
    assert len(expected) == 4 and expected[1][1] == "it's" and expected[2][1] == 'say "hi"'
    ev.step(f"query worked in the workshop ({first['query_id']}): {len(expected)} rows incl. quotes")
    recorded = sql  # the workshop editor holds the SQL that just ran

    pub = api.json_ok("GET", "/api/v1/settings/public")
    from urllib.parse import urlparse
    u = urlparse(pub["public_trino_url"])
    host, port = u.hostname, u.port or 8080
    snippets = _generate_snippets(recorded, host, port)
    ev.data("snippet_ids", sorted(snippets))
    assert {"python_trino", "pandas_sqlalchemy", "jdbc_java", "dbt", "curl_rest", "console_api_curl", "sidecar"} \
        <= set(snippets), snippets.keys()
    for k, s in snippets.items():
        assert s["code"].strip() and s["filename"], k
        assert not re.search(r"password[\"']?\s*[:=,]\s*[\"'][^\"'${]", s["code"], re.I), k  # never inlined
    ev.step("all 7 targets generated: " + ", ".join(sorted(snippets)))

    # ---- Python: the SQL literal survives (quotes, double quotes) and the script returns the same rows live
    py = snippets["python_trino"]["code"]
    tree = ast.parse(py)
    lit = next(n.value.value for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == "sql")
    assert lit.strip() == _norm(sql), lit
    assert f'host="{host}"' in py and f"port={port}" in py and f'schema="{SCHEMA}"' in py
    lib = _trino_lib()
    if lib:
        env = {**os.environ, "PYTHONPATH": lib}
        cp = subprocess.run([sys.executable, "-I", "-c",
                             "import sys; sys.path.insert(0, sys.argv[1]); exec(compile(open(sys.argv[2]).read(),"
                             " 'snippet', 'exec'))", lib, str(_write(SCRATCH / "trino_query.py", py))],
                            capture_output=True, text=True, env=env, timeout=120)
        assert cp.returncode == 0, cp.stderr[-800:]
        got = [ast.literal_eval(line) for line in cp.stdout.strip().splitlines()]
        assert [[r["id"], r["note"]] for r in got] == expected, got
        ev.step(f"executed the generated Python (trino.dbapi) live: {len(got)} rows identical to the workshop result")
    else:
        ev.step("trino python client not installable here: Python snippet checked structurally only")
    pd_code = snippets["pandas_sqlalchemy"]["code"]
    assert f'create_engine("trino://accept_s5_dev@{host}:{port}/iceberg/{SCHEMA}")' in pd_code
    ast.parse(pd_code)

    # ---- curl over the Trino REST protocol: run the real script (jq when present, else the POST + nextUri loop)
    sh = snippets["curl_rest"]["code"]
    assert f'TRINO_URL="http://{host}:{port}"' in sh and "X-Trino-User: accept_s5_dev" in sh
    rows = _run_curl_rest(sh, ev)
    assert [[int(r[0]), r[1]] for r in rows] == expected, rows
    ev.step(f"executed the generated curl (Trino REST) live: {len(rows)} rows identical")

    # ---- curl against the Console API
    sh2 = snippets["console_api_curl"]["code"]
    bash = shutil.which("bash")
    assert bash and "/api/v1/query" in sh2 and "X-Console-User: accept_s5_dev" in sh2
    cp = subprocess.run([bash, "-c", sh2], capture_output=True, text=True, timeout=120)
    assert cp.returncode == 0, cp.stderr
    res = json.loads(cp.stdout)
    assert res.get("error") is None, res
    ev.step(f"executed the generated curl (Console API): state={res.get('state')} query_id={res.get('query_id')}")
    got = list(res.get("rows") or [])
    tok = res.get("next_token")
    while tok:
        page = api.json_ok("GET", f"/api/v1/query/{res['query_id']}/results", params={"token": tok},
                           user="accept_s5_dev")
        got += page.get("rows") or []
        tok = page.get("next_token")
    assert [[int(r[0]), r[1]] for r in got] == expected, got

    # ---- dbt, JDBC, sidecar
    dbt = snippets["dbt"]
    assert "type: trino" in dbt["code"] and f"host: {host}" in dbt["code"] and "database: iceberg" in dbt["code"]
    model = dbt["companions"][0]
    # the model reads the table through a dbt source() (declared in models/sources.yml) so dbt tracks lineage
    src_sql = _norm(sql).replace(f"iceberg.{SCHEMA}.accept_s5_snippets", f"{{{{ source('{SCHEMA}', 'accept_s5_snippets') }}}}")
    assert model["filename"].endswith(".sql") and src_sql in model["code"] and "materialized='table'" in model["code"]
    srcs = {f["filename"]: f["code"] for f in dbt["companions"]}.get("models/sources.yml", "")
    assert f"name: {SCHEMA}" in srcs and "database: iceberg" in srcs and "- name: accept_s5_snippets" in srcs, srcs
    jdbc = snippets["jdbc_java"]["code"]
    assert f"jdbc:trino://{host}:{port}/iceberg/{SCHEMA}" in jdbc and "executeQuery" in jdbc
    sc = snippets["sidecar"]
    assert sc["filename"] == "starkey.env" and f"STARKEY_STARBURST_SCHEMA={SCHEMA}" in sc["code"]
    assert "/query" in sc["companions"][0]["code"] and "accept_s5_snippets" in sc["companions"][0]["code"]
    ev.step("dbt profile+model+sources.yml, JDBC url and Starkey sidecar env + /query call match the query's connection and table")


def _write(p: Path, text: str) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _run_curl_rest(script: str, ev) -> list[list]:
    bash = shutil.which("bash")
    assert bash, "bash is needed to run the generated curl snippet"
    if shutil.which("jq"):
        cp = subprocess.run([bash, "-c", script], capture_output=True, text=True, timeout=180)
        assert cp.returncode == 0, cp.stderr
        out = []
        for line in cp.stdout.strip().splitlines():
            a, _, b = line.partition("\t")
            out.append([a, b])
        return out
    # no jq: run the script's POST for real, then follow nextUri the way its loop does
    ev.step("jq not installed: executing the snippet's POST, following nextUri in python")
    head = script.split("while true; do")[0] + 'echo "$resp"\n'
    cp = subprocess.run([bash, "-c", head], capture_output=True, text=True, timeout=120)
    assert cp.returncode == 0, cp.stderr
    import httpx
    resp = json.loads(cp.stdout)
    rows: list[list] = []
    user = next(ln.split(": ")[1].strip(' \\"') for ln in script.splitlines() if "X-Trino-User" in ln)
    while True:
        assert not resp.get("error"), resp["error"]
        rows += resp.get("data") or []
        if not resp.get("nextUri"):
            return rows
        resp = httpx.get(resp["nextUri"], headers={"X-Trino-User": user}, timeout=60).json()


# ================================================================================================ S5.2
def _suggest(api, user="accept_s5_dev", **params):
    r = api.json_ok("GET", "/api/v1/autocomplete/suggest", params=params, user=user)
    assert isinstance(r, list), r
    return r


def test_autocomplete_is_context_aware(api, trino, evidence):
    ev = evidence("S5.2")
    _ensure_tables(trino)
    api.json_ok("POST", "/api/v1/autocomplete/refresh")

    r = _suggest(api, prefix="ice", context_sql="SELECT * FROM ice")
    assert r[0]["label"] == "iceberg" and r[0]["kind"] == "catalog", r[:3]
    ev.step(f"'FROM ice' -> {[x['label'] for x in r[:3]]}, iceberg ranked first")

    r = _suggest(api, context_sql=f"SELECT * FROM iceberg.{SCHEMA}.")
    labels = {x["label"] for x in r if x["kind"] == "table"}
    assert {"accept_s5_hot", "accept_s5_cold", "accept_s5_snippets"} <= labels, r
    assert all(x["kind"] == "table" for x in r), "after catalog.schema. only tables are offered"
    ev.step(f"'FROM iceberg.{SCHEMA}.' -> tables {sorted(labels)}")

    sql = f"SELECT x. FROM {HOT} x"
    r = _suggest(api, context_sql=sql, cursor=len("SELECT x."))
    cols = {x["label"] for x in r if x["kind"] == "column"}
    assert {"id", "region", "amount", "note"} <= cols, r
    ev.step(f"alias 'x.' resolves to {HOT} columns {sorted(cols)}")

    r = _suggest(api, prefix="reg", context_sql=f"SELECT reg FROM {HOT}", cursor=len("SELECT reg"))
    assert r and r[0]["label"] == "region", r[:3]


def test_autocomplete_ranks_by_popularity(api, trino, wait_until, evidence):
    ev = evidence("S5.2")
    _ensure_tables(trino)
    ev.step(f"run {HOT} 8x (selecting region) as accept_s5_dev; {COLD} stays unread by users")
    for i in range(8):
        trino(f"SELECT region, sum(amount) FROM {HOT} WHERE id >= {i % 2} GROUP BY region",
              user="accept_s5_dev", source="console-acceptance")
    ctx_sql = f"SELECT * FROM iceberg.{SCHEMA}."

    def ranked():
        api.json_ok("POST", "/api/v1/autocomplete/refresh")
        r = _suggest(api, user="accept_s5_other", context_sql=ctx_sql)
        t = {x["label"]: x for x in r if x["kind"] == "table"}
        hot, cold = t.get("accept_s5_hot"), t.get("accept_s5_cold")
        if hot and cold and hot["usage_count"] >= 8:
            return r, hot, cold
        return None

    r, hot, cold = wait_until(ranked, timeout=150, interval=5, desc="usage popularity to include the 8 reads")
    labels = [x["label"] for x in r]
    ev.data("table_suggestions", [(x["label"], x["usage_count"], x["score"]) for x in r])
    ev.step(f"hot: usage={hot['usage_count']} score={hot['score']}; cold: usage={cold['usage_count']} "
            f"score={cold['score']}; order={labels}")
    assert hot["usage_count"] > cold["usage_count"]
    assert hot["score"] > cold["score"]
    assert labels.index("accept_s5_hot") < labels.index("accept_s5_cold")

    # per-user boost: the user who actually read it in the last 7 days scores it higher than a stranger
    mine = {x["label"]: x for x in _suggest(api, user="accept_s5_dev", context_sql=ctx_sql)}
    assert mine["accept_s5_hot"]["score"] > hot["score"], (mine["accept_s5_hot"], hot)
    ev.step(f"personal boost: accept_s5_dev sees score {mine['accept_s5_hot']['score']} vs stranger {hot['score']}")

    # columns: the column read in queries ranks above never-read columns of the same table
    def col_ranked():
        api.json_ok("POST", "/api/v1/autocomplete/refresh")
        c = _suggest(api, user="accept_s5_other", context_sql=f"SELECT x. FROM {HOT} x", cursor=len("SELECT x."))
        cols = [x for x in c if x["kind"] == "column"]
        by = {x["label"]: x for x in cols}
        return (cols, by) if by.get("region", {}).get("usage_count", 0) > 0 else None

    cols, by = wait_until(col_ranked, timeout=150, interval=5, desc="column usage to be visible")
    ev.step(f"columns: {[(x['label'], x['usage_count']) for x in cols]}")
    assert by["region"]["usage_count"] > by["note"]["usage_count"]
    assert [x["label"] for x in cols].index("region") < [x["label"] for x in cols].index("note")


def test_explorer_search_ranks_more_used_higher(api, trino, wait_until, evidence):
    ev = evidence("S5.2")
    _ensure_tables(trino)
    ev.step("reindex explorer search (admin) so the accept_s5 tables are searchable")
    rep = api.json_ok("POST", "/api/v1/explorer_search/reindex")
    ev.data("reindex", rep)

    def found():
        r = api.json_ok("GET", "/api/v1/explorer_search/", params={"q": "accept_s5_hot", "limit": 20})
        return r if any(i["fqn"] == HOT.lower() for i in r["items"]) else None

    res = wait_until(found, timeout=60, interval=3, desc="search to find accept_s5_hot")
    top = res["items"][0]
    ev.step(f"search 'accept_s5_hot' top hit {top['object_type']} {top['fqn']} reads_30d={top['reads_30d']}")
    assert top["fqn"] == HOT
    col = api.json_ok("GET", "/api/v1/explorer_search/", params={"q": "region", "limit": 50})
    assert any(i["object_type"] == "column" and i["fqn"] == HOT for i in col["items"]), col["items"][:5]

    # popularity: of the two same-shaped tables, the more-read one is listed first for a shared query
    both = api.json_ok("GET", "/api/v1/explorer_search/", params={"q": "accept_s5", "types": "table", "limit": 50})
    order = [i["fqn"] for i in both["items"]]
    hits = {i["fqn"]: i for i in both["items"]}
    assert HOT in hits and COLD in hits, order
    ev.step(f"'accept_s5' tables: hot reads={hits[HOT]['reads_30d']} cold reads={hits[COLD]['reads_30d']}; {order[:4]}")
    assert hits[HOT]["reads_30d"] > hits[COLD]["reads_30d"]
    assert order.index(HOT) < order.index(COLD)


# ================================================================================================ S5.3
def _seed_daily(api, trino, sql: str, user: str, days: int = 10, hour: int = 8) -> None:
    """`days` consecutive past days of one successful SELECT at hour:15 UTC, through the real ingest endpoint."""
    today = datetime.now(UTC).replace(hour=hour, minute=15, second=0, microsecond=0)
    for i in range(1, days + 1):
        _post_event(api, sql=sql, user=user, source="accept-s5-bi", query_type="SELECT",
                    inputs=[(HOT, ["id"], None)], end_time=today - timedelta(days=i), wall_s=1.0)


def _wait_events(api, wait_until, user: str, fp_sql_marker: str, n: int):
    def ready():
        r = api.json_ok("GET", "/api/v1/query_events", params={"user": user, "limit": 200, "since": "30d"})
        items = r["items"] if isinstance(r, dict) else r
        return [i for i in items if fp_sql_marker in (i.get("sql") or "")] if \
            len([i for i in items if fp_sql_marker in (i.get("sql") or "")]) >= n else None

    return wait_until(ready, timeout=90, interval=2, desc=f"{n} seeded events to be ingested")


def test_personal_profile_detects_daily_query_and_turns_it_into_a_check(api, trino, wait_until, evidence):
    ev = evidence("S5.3")
    _ensure_tables(trino)
    user = "accept_s5_dev"
    tag = uuid.uuid4().hex[:8]
    daily_sql = f"SELECT count(*) AS accept_s5_daily_{tag} FROM {HOT}"
    rare_sql = f"SELECT count(*) AS accept_s5_rare_{tag} FROM {HOT}"
    ev.step(f"seed 10 consecutive days of {daily_sql!r} at 08:15 UTC and 2 runs of a rare query, as {user}")
    _seed_daily(api, trino, daily_sql, user)
    for _ in range(2):
        _post_event(api, sql=rare_sql, user=user, source="accept-s5-bi", inputs=[(HOT, ["id"], None)])
    _wait_events(api, wait_until, user, f"accept_s5_daily_{tag}", 10)

    mine = api.json_ok("GET", "/api/v1/user_profile/me/recurring", params={"days": 14}, user=user)
    items = {i["sample_sql"]: i for i in mine["items"]}
    daily = items[daily_sql]
    ev.data("recurring_item", daily)
    ev.step(f"/me/recurring: runs={daily['runs']} active_days={daily['active_days']} daily={daily['daily']} "
            f"median_hour={daily['median_hour']} suggested_cron={daily['suggested_cron']}")
    assert daily["daily"] is True and daily["runs"] == 10 and daily["active_days"] == 10
    assert daily["median_hour"] == 8 and daily["suggested_cron"] == "0 8 * * *"
    assert sum(daily["series"]) == 10 and len(daily["series"]) == 14
    assert items[rare_sql]["daily"] is False  # twice is not daily
    assert mine["items"].index(daily) < mine["items"].index(items[rare_sql]), "daily queries are listed first"
    fp = daily["fingerprint"]

    # privacy: another non-admin cannot read it, an admin can
    assert api.get(f"/api/v1/user_profile/users/{user}/recurring", user="accept_s5_other").status_code == 403
    admin_view = api.json_ok("GET", f"/api/v1/user_profile/users/{user}/recurring", params={"days": 14})
    assert fp in {i["fingerprint"] for i in admin_view["items"]}
    prof = api.json_ok("GET", f"/api/v1/user_profile/users/{user}/profile", params={"days": 14}, user=user)
    assert prof["totals"]["queries"] >= 12 and sum(map(sum, prof["heatmap"])) == prof["totals"]["queries"]

    # ---- one click: preview, then create with a violated row-count assertion (select count(*) returns 1 row)
    prev = api.json_ok("GET", "/api/v1/profile_to_check/from-fingerprint", params={"fingerprint": fp}, user=user)
    assert prev["fqn"] == HOT and prev["suggested_cron"] == "0 8 * * *" and prev["owner"] == user
    assert api.get("/api/v1/profile_to_check/from-fingerprint", params={"fingerprint": fp},
                   user="accept_s5_other").status_code == 403
    r = api.post("/api/v1/profile_to_check/from-fingerprint", user=user, json={
        "fingerprint": fp, "assertion": {"type": "row_count_between", "min": 5, "max": 10}})
    assert r.status_code == 201, r.text
    made = r.json()
    ev.data("created", made)
    ev.step(f"created check {made['check_id']} + schedule {made['schedule_id']} cron={made['cron']}")
    try:
        assert made["cron"] == "0 8 * * *" and made["schedule_id"]
        sch = api.json_ok("GET", f"/api/v1/schedules/schedules/{made['schedule_id']}")
        assert sch["target_type"] == "check" and sch["target_id"] == str(made["check_id"])
        assert sch["cron"] == "0 8 * * *" and sch["enabled"] is True and sch["next_run_at"]
        chk = api.json_ok("GET", f"/api/v1/quality_checks/checks/{made['check_id']}")
        assert chk["source_fingerprint"] == fp and chk["fqn"] == HOT and chk["owner"] == user
        assert api.get("/api/v1/profile_to_check/from-fingerprint", params={"fingerprint": "nope"},
                       user=user).status_code == 404

        # violated assertion: the check fails and an incident opens
        run = api.json_ok("POST", f"/api/v1/quality_checks/checks/{made['check_id']}/run", user=user)
        ev.step(f"ran the new check: status={run['status']} observed={run['observed_value']} msg={run['message']}")
        assert run["status"] == "fail", run

        def incident():
            inc = api.json_ok("GET", "/api/v1/incidents", params={"kind": "quality_fail", "fqn": HOT,
                                                                  "status": "active"})["items"]
            return next((i for i in inc if i["dedup_key"] == f"check:{made['check_id']}"), None)

        inc = wait_until(incident, timeout=45, interval=2, desc="quality_fail incident for the profile check")
        ev.step(f"incident #{inc['id']} opened: {inc['title']}")
        assert inc["severity"] == "warning"
    finally:
        api.delete(f"/api/v1/quality_checks/checks/{made['check_id']}")
        api.delete(f"/api/v1/schedules/schedules/{made['schedule_id']}")

    # non-SELECT: an INSERT fingerprint cannot be scheduled
    ins_sql = f"INSERT INTO {COLD} SELECT * FROM {COLD} WHERE id < 0 AND note <> '{tag}'"
    qid = _post_event(api, sql=ins_sql, user=user, source="accept-s5-bi", query_type="INSERT",
                      inputs=[(COLD, ["id"], None)], output=(COLD, []))
    ins_fp = wait_until(lambda: api.json_ok("GET", f"/api/v1/query_events/{qid}", user=user).get("fingerprint"),
                        timeout=60, interval=2, desc="insert event ingested")
    bad = api.post("/api/v1/profile_to_check/from-fingerprint", user=user,
                   json={"fingerprint": ins_fp, "assertion": {"type": "non_empty"}})
    assert bad.status_code == 422, bad.text
    ev.step(f"non-SELECT fingerprint rejected with 422: {bad.json()}")


def test_profile_check_runs_on_schedule(api, trino, wait_until, evidence):
    ev = evidence("S5.3")
    _ensure_tables(trino)
    user = "accept_s5_dev"
    tag = uuid.uuid4().hex[:8]
    sql = f"SELECT id, region AS accept_s5_sched_{tag} FROM {HOT} WHERE id > 0"
    qid = _post_event(api, sql=sql, user=user, source="accept-s5-bi", inputs=[(HOT, ["id", "region"], None)])
    fp = wait_until(lambda: api.json_ok("GET", f"/api/v1/query_events/{qid}", user=user).get("fingerprint"),
                    timeout=60, interval=2, desc="event ingested")
    r = api.post("/api/v1/profile_to_check/from-fingerprint", user=user, json={
        "fingerprint": fp, "cron": "* * * * *", "assertion": {"type": "non_empty"}})
    assert r.status_code == 201, r.text
    made = r.json()
    ev.step(f"profile query -> check {made['check_id']} scheduled every minute (schedule {made['schedule_id']})")
    try:
        def ran():
            runs = api.json_ok("GET", f"/api/v1/quality_checks/checks/{made['check_id']}/runs")["items"]
            return [x for x in runs if x["trigger"] != "manual"] or None

        runs = wait_until(ran, timeout=150, interval=5, desc="the schedule to run the check")
        ev.step(f"scheduled run: trigger={runs[0]['trigger']} status={runs[0]['status']} "
                f"observed={runs[0]['observed_value']}")
        assert runs[0]["status"] == "pass" and float(runs[0]["observed_value"]) == 1.0

        fires = api.json_ok("GET", f"/api/v1/schedules/schedules/{made['schedule_id']}/fires")["items"]
        assert fires, "schedule fired"
    finally:
        api.delete(f"/api/v1/quality_checks/checks/{made['check_id']}")
        api.delete(f"/api/v1/schedules/schedules/{made['schedule_id']}")


def test_deleted_profile_check_can_be_recreated(api, trino, wait_until, evidence):
    """Turning the same personal query into a check again after deleting the first one must work."""
    ev = evidence("S5.3")
    _ensure_tables(trino)
    user = "accept_s5_dev"
    tag = uuid.uuid4().hex[:8]
    sql = f"SELECT id AS accept_s5_redo_{tag} FROM {HOT}"
    qid = _post_event(api, sql=sql, user=user, source="accept-s5-bi", inputs=[(HOT, ["id"], None)])
    fp = wait_until(lambda: api.json_ok("GET", f"/api/v1/query_events/{qid}", user=user).get("fingerprint"),
                    timeout=60, interval=2, desc="event ingested")
    body = {"fingerprint": fp, "assertion": {"type": "non_empty"}}
    first = api.post("/api/v1/profile_to_check/from-fingerprint", user=user, json=body)
    assert first.status_code == 201, first.text
    made = first.json()
    leftovers = [made["schedule_id"]]
    try:
        gone = api.delete(f"/api/v1/quality_checks/checks/{made['check_id']}")
        assert gone.status_code == 200, gone.text
        ev.step(f"deleted check {made['check_id']}; its schedule {made['schedule_id']} is what is left")
        again = api.post("/api/v1/profile_to_check/from-fingerprint", user=user, json=body)
        ev.step(f"second one-click create for the same query -> HTTP {again.status_code}: {again.text[:200]}")
        assert again.status_code == 201, again.text
        leftovers.append(again.json()["schedule_id"])
        api.delete(f"/api/v1/quality_checks/checks/{again.json()['check_id']}")
    finally:
        for sid in leftovers:
            api.delete(f"/api/v1/schedules/schedules/{sid}")


# ================================================================================================ S5.4
CAL_USER = "accept_s5_cal"  # owner of every calendar test schedule: scoping by owner keeps other sections' schedules out


def _mk_schedule(api, name: str, cron: str, tz: str = "UTC", target_type: str = "check", target_id: str = "999005",
                 **kw) -> dict:
    existing = api.json_ok("GET", "/api/v1/schedules/schedules", params={"limit": 1000})["items"]
    for s in existing:
        if s["name"] == name:
            api.delete(f"/api/v1/schedules/schedules/{s['id']}")
    return api.json_ok("POST", "/api/v1/schedules/schedules", user=CAL_USER, json={
        "name": name, "target_type": target_type, "target_id": target_id, "target_name": name, "cron": cron,
        "timezone": tz, **kw})


def _occ(api, frm: datetime, to: datetime, **params):
    params.setdefault("owner", CAL_USER)
    r = api.json_ok("GET", "/api/v1/calendar/occurrences",
                    params={"from": frm.isoformat(), "to": to.isoformat(), **params})
    return r["items"]


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def test_calendar_expansion_overlaps_and_next(api, evidence):
    ev = evidence("S5.4")
    ids: list[str] = []
    try:
        base = (datetime.now(UTC) + timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = base + timedelta(days=1)
        hourly = _mk_schedule(api, "accept_s5_cal_hourly", "7 * * * *", target_id="999010")
        trio = [_mk_schedule(api, f"accept_s5_cal_trio_{c}", "41 13 * * *", target_id=f"99902{n}")
                for n, c in enumerate("abc")]
        soon_at = (datetime.now(UTC) + timedelta(minutes=4)).replace(second=0, microsecond=0)
        soon = _mk_schedule(api, "accept_s5_cal_soon", f"{soon_at.minute} {soon_at.hour} * * *", target_id="999011")
        ids += [hourly["id"], soon["id"], *[s["id"] for s in trio]]
        ev.step(f"created (owner {CAL_USER}): hourly '7 * * * *', three simultaneous '41 13 * * *', and one at "
                f"{soon_at:%H:%M} UTC today")

        occ = [o for o in _occ(api, base, day_end) if o["schedule_id"] == hourly["id"]]
        assert len(occ) == 24, len(occ)
        assert {_t(o["start"]).minute for o in occ} == {7} and all(o["state"] == "planned" for o in occ)
        assert _t(occ[0]["end"]) - _t(occ[0]["start"]) == timedelta(minutes=5)
        ev.step(f"'7 * * * *' over one day -> {len(occ)} planned occurrences, each 5 min long")

        conf = api.json_ok("GET", "/api/v1/calendar/conflicts", params={
            "from": base.isoformat(), "to": day_end.isoformat(), "min_concurrency": 3, "owner": CAL_USER})["items"]
        ev.data("conflicts", conf)
        ev.step(f"conflicts (owner-scoped, min_concurrency 3): {conf}")
        assert len(conf) == 1, conf
        c = conf[0]
        assert c["concurrency"] == 3 and {s["id"] for s in trio} == set(c["schedule_ids"])
        assert _t(c["start"]) == base + timedelta(hours=13, minutes=41)
        assert _t(c["end"]) == base + timedelta(hours=13, minutes=46)
        two = api.json_ok("GET", "/api/v1/calendar/conflicts", params={
            "from": base.isoformat(), "to": day_end.isoformat(), "min_concurrency": 4, "owner": CAL_USER})["items"]
        assert two == [], "no window of 4 overlapping runs exists"

        nxt = api.json_ok("GET", "/api/v1/calendar/next", params={"limit": 100})["items"]
        starts = [_t(o["start"]) for o in nxt]
        assert starts == sorted(starts) and starts[0] > datetime.now(UTC) - timedelta(minutes=1)
        mine = [o for o in nxt if o["schedule_id"] == soon["id"]]
        assert mine and _t(mine[0]["start"]) == soon_at and mine[0]["state"] == "planned", nxt[:5]
        expect = api.json_ok("GET", f"/api/v1/schedules/schedules/{soon['id']}/next", params={"n": 1})["items"][0]
        assert _t(mine[0]["start"]) == _t(expect)
        ev.step(f"/next lists the {soon_at:%H:%M} job in time order, equal to schedules/{{id}}/next ({expect})")

        # the existing platform schedules (Acme DAG at 06:00 UTC) show on the same calendar
        tomorrow = (datetime.now(UTC) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        dags = [o for o in _occ(api, tomorrow, tomorrow + timedelta(days=1), target_type="dag", owner="eve.etl")
                if o["name"].startswith("acme_daily_revenue")]
        assert dags and _t(dags[0]["start"]).hour == 6 and dags[0]["target_type"] == "dag"
        ev.step(f"Acme DAG schedule appears tomorrow at {dags[0]['start']}")
    finally:
        for sid in ids:
            api.delete(f"/api/v1/schedules/schedules/{sid}")


def test_calendar_dst_and_cap(api, evidence):
    ev = evidence("S5.4")
    ids: list[str] = []
    try:
        ny = _mk_schedule(api, "accept_s5_cal_dst", "0 9 * * *", tz="America/New_York", target_id="999030")
        ids.append(ny["id"])
        occ = []
        for d in (12, 13, 14, 15):  # one day per request keeps the platform-wide 5000 cap out of the picture
            frm = datetime(2027, 3, d, 0, 0, tzinfo=UTC)
            occ += [o for o in _occ(api, frm, frm + timedelta(days=1)) if o["schedule_id"] == ny["id"]]
        local = [_t(o["start"]).astimezone(ZoneInfo("America/New_York")) for o in occ]
        utc_hours = [_t(o["start"]).hour for o in occ]
        ev.step(f"09:00 America/New_York across the 2027-03-14 DST change -> UTC hours {utc_hours}")
        assert [d.hour for d in local] == [9] * len(occ) and len(occ) >= 4
        assert utc_hours[0] == 14 and utc_hours[-1] == 13, utc_hours  # EST (UTC-5) before, EDT (UTC-4) after

        minutely = _mk_schedule(api, "accept_s5_cal_minutely", "* * * * *", target_id="999031")
        ids.append(minutely["id"])
        far = datetime.now(UTC) + timedelta(days=5)
        r = api.get("/api/v1/calendar/occurrences", params={
            "from": far.isoformat(), "to": (far + timedelta(days=30)).isoformat(), "owner": CAL_USER})
        ev.step(f"every-minute schedule over 30 days -> HTTP {r.status_code}: {r.text[:140]}")
        # a dense schedule is summarised per hour (collapsed items with a count) instead of failing the page
        assert r.status_code == 200, r.text[:300]
        mine = [o for o in r.json()["items"] if o["schedule_id"] == minutely["id"]]
        assert mine and all(o.get("collapsed") for o in mine), mine[:3]
        assert sum(o["count"] for o in mine) == 30 * 24 * 60, sum(o["count"] for o in mine)
        ev.step(f"collapsed into {len(mine)} hourly summaries totalling {sum(o['count'] for o in mine)} fires")
        # the raw-expansion ceiling still protects the API
        huge = api.get("/api/v1/calendar/occurrences", params={
            "from": far.isoformat(), "to": (far + timedelta(days=150)).isoformat(), "owner": CAL_USER})
        ev.step(f"every-minute schedule over 150 days -> HTTP {huge.status_code}: {huge.text[:140]}")
        assert huge.status_code == 413
        small = api.get("/api/v1/calendar/occurrences", params={
            "from": far.isoformat(), "to": (far + timedelta(hours=1)).isoformat(), "owner": CAL_USER})
        assert small.status_code == 200 and len([o for o in small.json()["items"]
                                                 if o["schedule_id"] == minutely["id"]]) == 60
    finally:
        for sid in ids:
            api.delete(f"/api/v1/schedules/schedules/{sid}")


def test_calendar_shows_real_past_runs(api, trino, wait_until, evidence):
    ev = evidence("S5.4")
    _ensure_tables(trino)
    chk = api.json_ok("POST", "/api/v1/quality_checks/checks", json={
        "fqn": COLD, "name": f"accept_s5_cal_check_{uuid.uuid4().hex[:6]}", "kind": "row_count_min",
        "params": {"min": 0}, "severity": "info", "cron": "* * * * *"})
    try:
        scheds = api.json_ok("GET", "/api/v1/schedules/schedules", params={
            "target_type": "check", "target_id": str(chk["id"])})["items"]
        assert len(scheds) == 1 and scheds[0]["cron"] == "* * * * *"
        sid = scheds[0]["id"]
        start = datetime.now(UTC) - timedelta(minutes=1)

        def fired():
            occ = [o for o in _occ(api, start, datetime.now(UTC) + timedelta(minutes=3), owner=None)
                   if o["schedule_id"] == sid and o["state"] in ("succeeded", "failed")]
            return occ or None

        occ = wait_until(fired, timeout=180, interval=5, desc="the minutely schedule to fire and finish")
        ev.step(f"calendar past occurrences for the schedule: {[(o['start'], o['state']) for o in occ]}")
        assert occ[0]["state"] == "succeeded"
        planned = [o for o in _occ(api, datetime.now(UTC), datetime.now(UTC) + timedelta(minutes=3), owner=None)
                   if o["schedule_id"] == sid]
        assert planned and all(o["state"] == "planned" for o in planned), planned
    finally:
        api.delete(f"/api/v1/quality_checks/checks/{chk['id']}")
        for sc in api.json_ok("GET", "/api/v1/schedules/schedules", params={
                "target_type": "check", "target_id": str(chk["id"])})["items"]:
            api.delete(f"/api/v1/schedules/schedules/{sc['id']}")


def test_calendar_detects_periodic_jobs(api, wait_until, evidence):
    ev = evidence("S5.4")
    tag = uuid.uuid4().hex[:8]
    user = f"accept_s5_cron_{tag}"
    hourly_sql = f"SELECT count(*) AS accept_s5_hourly_{tag} FROM {HOT}"
    random_sql = f"SELECT count(*) AS accept_s5_random_{tag} FROM {HOT}"
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    for i in range(1, 7):  # exactly hourly, six runs
        _post_event(api, sql=hourly_sql, user=user, source="accept-s5-etl", inputs=[(HOT, ["id"], None)],
                    end_time=now - timedelta(hours=i), wall_s=2.0)
    for gap in (170, 130, 95, 40, 12, 3):  # irregular
        _post_event(api, sql=random_sql, user=user, source="accept-s5-etl", inputs=[(HOT, ["id"], None)],
                    end_time=now - timedelta(minutes=gap), wall_s=2.0)

    def detected():
        d = api.json_ok("GET", "/api/v1/calendar/detected")["items"]
        mine = {i["sample_sql"]: i for i in d if i["user"] == user}
        return mine if hourly_sql in mine else None

    mine = wait_until(detected, timeout=90, interval=3, desc="hourly job to be detected")
    h = mine[hourly_sql]
    ev.data("detected", h)
    ev.step(f"detected hourly job: interval_s={h['interval_s']} suggested_cron={h['suggested_cron']} runs={h['runs']}")
    assert abs(h["interval_s"] - 3600) <= 60 and h["runs"] == 6 and croniter.is_valid(h["suggested_cron"])
    assert random_sql not in mine, "irregular query must not be flagged as a schedule"

    ad = api.post(f"/api/v1/calendar/detected/{h['fingerprint']}/adopt", json={})
    assert ad.status_code == 201
    again = api.json_ok("GET", "/api/v1/calendar/detected")["items"]
    assert h["fingerprint"] not in {i["fingerprint"] for i in again}
    ev.step("adopted: it no longer shows up in the detected list")
