"""Live wishlist acceptance suite: fixtures that drive the running stack and record evidence.

Run (stack up):   cd api && python -m pytest tests_acceptance -m acceptance -q
                  scripts/verify.sh --acceptance
Tests only run with an explicit `-m` expression that selects `acceptance`; any other run (for example verify's
`-m "not integration"`) skips them, and the directory is outside pyproject `testpaths` anyway.

Fixtures
  api            httpx client on CONSOLE_API_URL (default http://localhost:8700). Sends X-Console-User (default
                 'admin', override per call with user=...) and its own X-Request-Id per call; records method, path,
                 status, request id and a trimmed response excerpt.  api.get/post/put/patch/delete(path, ...).
  trino          trino(sql, user=..., source=..., catalog=..., schema=...) -> dict: runs SQL through
                 POST /api/v1/query (pages until done), records the Trino query id, raises on query error
                 unless check=False.
  wait_until     wait_until(fn, timeout=60, interval=1, desc=...) -> first truthy fn() value, else fails.
  evidence       ev = evidence("S2.2", "TOP2") -> Evidence; ev.step("free text"), ev.data(key, value).
                 At teardown writes <evidence dir>/<ask id>/<test name>.json per ask id with: ask records,
                 steps, api calls, request ids, trino query ids, query_events rows for them, matching api/trino
                 log lines (<= 40) since the test started, and the result (passed/failed + message).
  names          names("s2") -> Names; names.schema -> 'accept_s2', names.obj('tbl') -> 'accept_s2_tbl'.

Evidence dir: CONSOLE_ACCEPTANCE_EVIDENCE_DIR, else the orchestrator's scratchpad scenario/evidence dir when it
exists, else <tmp>/trino-console-acceptance/evidence.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
API_URL = os.environ.get("CONSOLE_API_URL", "http://localhost:8700").rstrip("/")
COMPOSE_PROJECT = os.environ.get("CONSOLE_COMPOSE_PROJECT", "trino-console")
COMPOSE_FILE = REPO / "deploy" / "compose.yaml"
PG_USER = os.environ.get("CONSOLE_PG_USER", "console")
PG_DB = os.environ.get("CONSOLE_PG_DB", "console")
DEFAULT_USER = os.environ.get("CONSOLE_ACCEPTANCE_USER", "admin")
_SCRATCH_EVIDENCE = Path(
    "C:/Users/Syed/AppData/Local/Temp/claude/cf4f1a1cb21a4539/4a393b5a-bc91-4ba4-afce-66c53e15d449/scratchpad"
)
EXCERPT_CHARS = 600
MAX_LOG_LINES = 40
QUERY_ID_RE = re.compile(r"^\d{8}_\d{6}_\d{5}_[a-z0-9]{5}$")
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
# statement-protocol polling the API does for every query: noise that would crowd out the 40-line budget
_LOG_NOISE = re.compile(r"httpx: HTTP Request: (GET|DELETE) http://\S+/v1/statement/")


def evidence_root() -> Path:
    env = os.environ.get("CONSOLE_ACCEPTANCE_EVIDENCE_DIR")
    if env:
        return Path(env)
    if _SCRATCH_EVIDENCE.is_dir():
        return _SCRATCH_EVIDENCE / "scenario" / "evidence"
    return Path(tempfile.gettempdir()) / "trino-console-acceptance" / "evidence"


# ---------------------------------------------------------------------------------------------- collection gate
def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "acceptance: live wishlist acceptance test (opt-in with -m acceptance)")


def _api_up() -> bool:
    try:
        return httpx.get(f"{API_URL}/api/v1/health", timeout=3).status_code == 200
    except httpx.HTTPError:
        return False


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    mine = [i for i in items if HERE in Path(str(i.path)).resolve().parents]
    if not mine:
        return
    for item in mine:
        item.add_marker(pytest.mark.acceptance)
    markexpr = config.getoption("markexpr", "") or ""
    if not re.search(r"(?<!not )\bacceptance\b", markexpr):
        reason = "acceptance suite is opt-in: run with -m acceptance (scripts/verify.sh --acceptance)"
    elif not _api_up():
        reason = f"acceptance: Trino Console API not reachable at {API_URL}"
    else:
        return
    for item in mine:
        item.add_marker(pytest.mark.skip(reason=reason))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[Any]) -> Iterator[None]:
    outcome = yield
    rep = outcome.get_result()
    setattr(item, f"rep_{rep.when}", rep)


# ---------------------------------------------------------------------------------------------- asks catalog
_ASKS: dict[str, dict[str, Any]] | None = None


def load_asks() -> dict[str, dict[str, Any]]:
    global _ASKS
    if _ASKS is None:
        doc = yaml.safe_load((HERE / "asks.yaml").read_text(encoding="utf-8"))
        _ASKS = {a["id"]: a for a in doc["asks"]}
    return _ASKS


# ---------------------------------------------------------------------------------------------- recorder
class Recorder:
    """Per-test log of everything the fixtures did; Evidence serialises it."""

    def __init__(self, test_name: str):
        self.test_name = test_name
        self.slug = re.sub(r"[^a-z0-9]+", "", test_name.lower().removeprefix("test_"))[:24] or "t"
        self.started = datetime.now(UTC)
        self.calls: list[dict[str, Any]] = []
        self.steps: list[str] = []
        self.request_ids: list[str] = []
        self.query_ids: list[str] = []
        self.data: dict[str, Any] = {}
        self._n = 0

    def next_request_id(self) -> str:
        self._n += 1
        return f"acc-{self.slug}-{uuid.uuid4().hex[:6]}-{self._n}"

    def step(self, text: str) -> None:
        self.steps.append(f"{datetime.now(UTC).strftime('%H:%M:%S')} {text}")

    def add_query_id(self, qid: str | None) -> None:
        if qid and qid not in self.query_ids:
            self.query_ids.append(qid)


def _excerpt(resp: httpx.Response) -> Any:
    text = resp.text
    if len(text) <= EXCERPT_CHARS:
        try:
            return resp.json()
        except ValueError:
            return text
    return text[:EXCERPT_CHARS] + f"... [{len(text)} chars]"


class Api:
    """Recording httpx wrapper. Methods return the httpx.Response; `.json_ok(...)` asserts 2xx and returns JSON."""

    def __init__(self, rec: Recorder, base_url: str = API_URL, user: str = DEFAULT_USER):
        self.rec = rec
        self.user = user
        self.client = httpx.Client(base_url=base_url, timeout=120)

    def request(self, method: str, path: str, *, user: str | None = None, **kw: Any) -> httpx.Response:
        rid = self.rec.next_request_id()
        headers = {"X-Console-User": user or self.user, "X-Request-Id": rid, **kw.pop("headers", {})}
        t0 = time.perf_counter()
        try:
            resp = self.client.request(method, path, headers=headers, **kw)
        except httpx.RemoteProtocolError:
            # uvicorn closes idle keep-alive connections after 5s; a poll every 5s can race that close and reuse a
            # dead socket. Retry idempotent requests once on a fresh connection.
            if method.upper() not in ("GET", "HEAD", "PUT", "DELETE"):
                raise
            resp = self.client.request(method, path, headers=headers, **kw)
        rid_back = resp.headers.get("x-request-id", rid)
        self.rec.request_ids.append(rid_back)
        self.rec.calls.append({
            "method": method, "path": path, "params": kw.get("params"), "user": headers["X-Console-User"],
            "status": resp.status_code, "request_id": rid_back, "ms": round((time.perf_counter() - t0) * 1000),
            "response": _excerpt(resp),
        })
        if isinstance(body := _safe_json(resp), dict):
            self.rec.add_query_id(body.get("query_id") if isinstance(body.get("query_id"), str) else None)
        return resp

    def get(self, path: str, **kw: Any) -> httpx.Response:
        return self.request("GET", path, **kw)

    def post(self, path: str, **kw: Any) -> httpx.Response:
        return self.request("POST", path, **kw)

    def put(self, path: str, **kw: Any) -> httpx.Response:
        return self.request("PUT", path, **kw)

    def patch(self, path: str, **kw: Any) -> httpx.Response:
        return self.request("PATCH", path, **kw)

    def delete(self, path: str, **kw: Any) -> httpx.Response:
        return self.request("DELETE", path, **kw)

    def json_ok(self, method: str, path: str, **kw: Any) -> Any:
        resp = self.request(method, path, **kw)
        assert resp.is_success, f"{method} {path} -> {resp.status_code}: {resp.text[:400]}"
        return resp.json()

    def close(self) -> None:
        self.client.close()


def _safe_json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except ValueError:
        return None


class TrinoQueryFailed(AssertionError):
    pass


def make_trino(api: Api) -> Callable[..., dict[str, Any]]:
    def trino(sql: str, user: str | None = None, source: str = "console-acceptance", *, catalog: str | None = None,
              schema: str | None = None, client_tags: list[str] | None = None, check: bool = True,
              max_rows: int = 1000, timeout: float = 180) -> dict[str, Any]:
        """Run SQL through POST /api/v1/query and page to the end. Returns {query_id, state, columns, rows, error}."""
        tags = ["accept", *(client_tags or [])]
        body = {"sql": sql, "source": source, "client_tags": tags, "max_rows": max_rows,
                "catalog": catalog, "schema": schema}
        res = api.json_ok("POST", "/api/v1/query", json=body, user=user)
        rows = list(res.get("rows") or [])
        deadline = time.monotonic() + timeout
        while res.get("next_token") and not res.get("error"):
            if time.monotonic() > deadline:
                raise TrinoQueryFailed(f"query {res.get('query_id')} still running after {timeout}s")
            res = api.json_ok("GET", f"/api/v1/query/{res['query_id']}/results",
                              params={"token": res["next_token"], "max_rows": max_rows}, user=user)
            rows.extend(res.get("rows") or [])
        out = {"query_id": res.get("query_id"), "state": res.get("state"), "columns": res.get("columns"),
               "rows": rows, "error": res.get("error"), "update_type": res.get("update_type")}
        api.rec.step(f"trino [{out['query_id']}] {out['state']}: {' '.join(sql.split())[:160]}")
        if check and out["error"]:
            raise TrinoQueryFailed(f"{sql[:200]!r} failed: {out['error']}")
        return out

    return trino


# ---------------------------------------------------------------------------------------------- docker helpers
def _compose(*args: str, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "MSYS_NO_PATHCONV": "1"}
    return subprocess.run(
        ["docker", "compose", "-p", COMPOSE_PROJECT, "-f", str(COMPOSE_FILE), *args],
        cwd=REPO, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )


def psql(sql: str) -> str:
    """Run one statement in the console Postgres (psql -At); returns stdout. Raises on error."""
    cp = _compose("exec", "-T", "postgres", "psql", "-U", PG_USER, "-d", PG_DB, "-At", "-v", "ON_ERROR_STOP=1",
                  "-c", sql)
    if cp.returncode != 0:
        raise RuntimeError(f"psql failed ({cp.returncode}): {cp.stderr.strip()[:400]}")
    return cp.stdout


def psql_json(sql: str) -> Any:
    """psql_json("SELECT ...") -> list of row dicts (wraps the query in json_agg)."""
    out = psql(f"SELECT coalesce(json_agg(t), '[]'::json) FROM ({sql}) t").strip()
    return json.loads(out or "[]")


_EVENT_COLS = (
    "query_id, state, query_type, user_name, source, client_tags, catalog, schema_name, output_table, input_tables, "
    "written_rows, output_rows, processed_input_rows, create_time, end_time, wall_s, cpu_s, error_code, "
    "left(failure_message, 300) AS failure_message, left(sql, 300) AS sql, internal, completed_seq"
)


def query_events_for(query_ids: list[str], request_ids: list[str]) -> list[dict[str, Any]]:
    qids = [q for q in query_ids if QUERY_ID_RE.match(q)]
    tags = [f"rid:{r}" for r in request_ids if re.fullmatch(r"[A-Za-z0-9._-]{1,64}", r)]
    if not qids and not tags:
        return []
    conds = []
    if qids:
        conds.append("query_id IN (" + ",".join(f"'{q}'" for q in qids) + ")")
    if tags:
        conds.append("client_tags && ARRAY[" + ",".join(f"'{t}'" for t in tags) + "]::text[]")
    return psql_json(f"SELECT {_EVENT_COLS} FROM console.query_events WHERE {' OR '.join(conds)} ORDER BY id")


def log_lines(since: datetime, needles: list[str], limit: int = MAX_LOG_LINES) -> list[str]:
    needles = [n for n in needles if n]
    if not needles:
        return []
    since_s = (since - timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cp = _compose("logs", "--no-color", "--since", since_s, "api", "trino", timeout=120)
    out: list[str] = []
    for line in (cp.stdout + cp.stderr).splitlines():
        line = _ANSI.sub("", line).rstrip()
        if any(n in line for n in needles) and not _LOG_NOISE.search(line):
            out.append(line[:500])
            if len(out) >= limit:
                break
    return out


# ---------------------------------------------------------------------------------------------- evidence
class Evidence:
    def __init__(self, rec: Recorder, ask_ids: tuple[str, ...]):
        asks = load_asks()
        unknown = [a for a in ask_ids if a not in asks]
        if unknown:
            raise KeyError(f"unknown ask id(s) {unknown}; see tests_acceptance/asks.yaml")
        self.rec = rec
        self.ask_ids = ask_ids
        self.asks = [asks[a] for a in ask_ids]

    def step(self, text: str) -> None:
        self.rec.step(text)

    def data(self, key: str, value: Any) -> None:
        self.rec.data[key] = value

    def query_id(self, qid: str) -> None:
        """Attach a Trino query id the test learned some other way (job run, worker)."""
        self.rec.add_query_id(qid)

    def write(self, item: pytest.Item) -> list[Path]:
        rec = self.rec
        result = _result_of(item)
        events: list[dict[str, Any]] | str = []
        if rec.query_ids or rec.request_ids:
            events = _settle_events(rec)
        if isinstance(events, list):
            for e in events:  # queries the API ran for our requests (rid client tag) join the id list
                rec.add_query_id(e.get("query_id"))
        try:
            logs: list[str] | str = log_lines(rec.started, rec.request_ids + rec.query_ids)
        except Exception as exc:  # noqa: BLE001 - evidence is best-effort, never masks the test result
            logs = f"log collection failed: {exc}"
        doc = {
            "ask": None,  # set per file below
            "also_filed_under": [],
            "test": item.nodeid,
            "started_at": rec.started.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "result": result,
            "steps": rec.steps,
            "data": rec.data,
            "api_calls": rec.calls,
            "request_ids": rec.request_ids,
            "trino_query_ids": rec.query_ids,
            "query_events": events,
            "server_logs": logs,
        }
        paths = []
        for ask in self.asks:
            aid = ask["id"]
            doc["ask"] = ask
            doc["also_filed_under"] = [a for a in self.ask_ids if a != aid]
            p = evidence_root() / aid / f"{item.name}.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(doc, indent=2, default=str), encoding="utf-8")
            paths.append(p)
        return paths


def _settle_events(rec: Recorder, wait_s: float = 15) -> list[dict[str, Any]] | str:
    """query_events rows for the test's ids; waits briefly for completion events to land (listener is async)."""
    deadline = time.monotonic() + wait_s
    while True:
        try:
            rows = query_events_for(rec.query_ids, rec.request_ids)
        except Exception as exc:  # noqa: BLE001
            return f"query_events lookup failed: {exc}"
        have = {r["query_id"] for r in rows if r.get("end_time")}
        if all(q in have for q in rec.query_ids if QUERY_ID_RE.match(q)) or time.monotonic() > deadline:
            return rows
        time.sleep(1)


def _result_of(item: pytest.Item) -> dict[str, Any]:
    for when in ("setup", "call"):
        rep = getattr(item, f"rep_{when}", None)
        if rep is None:
            continue
        if rep.failed:
            return {"status": "failed", "phase": when, "message": str(rep.longrepr)[-2000:]}
        if rep.skipped:
            return {"status": "skipped", "phase": when, "message": str(rep.longrepr)[-500:]}
    rep = getattr(item, "rep_call", None)
    return {"status": "passed" if rep is not None and rep.passed else "unknown", "message": None}


# ---------------------------------------------------------------------------------------------- fixtures
@pytest.fixture
def recorder(request: pytest.FixtureRequest) -> Recorder:
    return Recorder(request.node.name)


@pytest.fixture
def api(recorder: Recorder) -> Iterator[Api]:
    client = Api(recorder)
    yield client
    client.close()


@pytest.fixture(scope="module")
def api_module(request: pytest.FixtureRequest) -> Iterator[Api]:
    """Module-scoped client for module-level setup fixtures (its calls are not attached to any test's evidence)."""
    client = Api(Recorder(f"module_{request.module.__name__.rsplit('.', 1)[-1]}"))
    yield client
    client.close()


@pytest.fixture
def trino(api: Api) -> Callable[..., dict[str, Any]]:
    return make_trino(api)


@pytest.fixture
def wait_until(recorder: Recorder) -> Callable[..., Any]:
    def wait(fn: Callable[[], Any], timeout: float = 60, interval: float = 1, desc: str = "condition") -> Any:
        t0 = time.monotonic()
        last: Any = None
        while True:
            try:
                last = fn()
            except AssertionError as exc:
                last = exc
            else:
                if last:
                    recorder.step(f"waited {time.monotonic() - t0:.1f}s for {desc}")
                    return last
            if time.monotonic() - t0 > timeout:
                pytest.fail(f"timed out after {timeout}s waiting for {desc}; last value: {last!r}"[:1500])
            time.sleep(interval)

    return wait


@pytest.fixture
def evidence(request: pytest.FixtureRequest, recorder: Recorder) -> Iterator[Callable[..., Evidence]]:
    made: list[Evidence] = []

    def make(*ask_ids: str) -> Evidence:
        ev = Evidence(recorder, ask_ids)
        made.append(ev)
        return ev

    yield make
    for ev in made:
        for p in ev.write(request.node):
            print(f"evidence: {p}")


class Names:
    """Object names for a section: schema 'accept_s2', objects 'accept_s2_<base>'."""

    def __init__(self, section: str):
        self.section = section.lower()
        self.schema = f"accept_{self.section}"

    def obj(self, base: str) -> str:
        return f"accept_{self.section}_{base}"


@pytest.fixture
def names() -> Callable[[str], Names]:
    return Names
