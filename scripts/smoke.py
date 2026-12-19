#!/usr/bin/env python3
"""Trino Console end-to-end smoke test, run by the orchestrator at each wave gate.

Read-only and re-runnable. It adapts to whatever features are installed: the
feature list comes from GET /api/v1/features and every installed feature's GET
routes are exercised from /openapi.json.

Usage:
    python scripts/smoke.py            # API and UI checks
    python scripts/smoke.py --api      # API checks only
    python scripts/smoke.py --ui       # UI checks only
    python scripts/smoke.py --json     # machine-readable result on stdout

Base URLs default to http://localhost:8700 (API) and http://localhost:3000 (UI),
overridable with CONSOLE_API_URL / CONSOLE_UI_URL or --api-url / --ui-url.

Exit status: 0 when every check passed, 1 when any check failed, 2 on usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from dataclasses import asdict, dataclass

import httpx

DEFAULT_API_URL = "http://localhost:8700"
DEFAULT_UI_URL = "http://localhost:3000"
SMOKE_USER = "admin"
POLL_TIMEOUT_S = 20.0
POLL_INTERVAL_S = 1.0
REQUEST_TIMEOUT_S = 30.0
TERMINAL_STATES = {"FINISHED", "FAILED", "CANCELED", "UNKNOWN"}
CORE_PREFIX = "/api/v1/"


class Fail(Exception):
    """A check's assertion did not hold."""


class Skip(Exception):
    """A check could not run because an earlier step it depends on failed."""


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    ms: int


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise Fail(message)


def _short(text: str, limit: int = 200) -> str:
    text = text.replace("\n", " ").strip()
    return text if len(text) <= limit else text[: limit - 3] + "..."


def poll_query_event(api: httpx.Client, tag: str, timeout_s: float | None = None) -> dict:
    """Wait until the query_events row for `tag` reaches a terminal state."""
    if timeout_s is None:
        timeout_s = POLL_TIMEOUT_S
    deadline = time.monotonic() + timeout_s
    last_state = "none"
    while True:
        r = api.get("/api/v1/query_events", params={"tag": tag, "limit": 5})
        expect(r.status_code == 200, f"query_events HTTP {r.status_code}: {_short(r.text)}")
        items = r.json().get("items", [])
        if items:
            row = items[0]
            last_state = str(row.get("state"))
            if last_state in TERMINAL_STATES:
                return row
        if time.monotonic() >= deadline:
            raise Fail(f"no terminal query_events row for tag {tag} within {timeout_s:.0f}s (last state: {last_state})")
        time.sleep(POLL_INTERVAL_S)


def check_query_and_events(api: httpx.Client, state: dict) -> str:
    tag = f"smoke-{uuid.uuid4().hex}"
    state["tag"] = tag
    r = api.post(
        "/api/v1/query",
        json={"sql": "SELECT count(*) FROM tpch.tiny.nation", "client_tags": [tag]},
    )
    expect(r.status_code == 200, f"POST /query HTTP {r.status_code}: {_short(r.text)}")
    body = r.json()
    expect(not body.get("error"), f"query error: {body.get('error')}")
    state["query_ok"] = True

    row = poll_query_event(api, tag)
    for field in ("cpu_s", "wall_s", "output_rows"):
        expect(row.get(field) is not None, f"query_events.{field} is not set (state {row.get('state')})")
    expect(row.get("internal") is False, f"query_events.internal is {row.get('internal')!r}, expected false")
    return f"state={row['state']} cpu_s={row['cpu_s']} wall_s={row['wall_s']} output_rows={row['output_rows']}"


def check_iceberg_snapshots(api: httpx.Client, state: dict) -> str:
    if not state.get("query_ok"):
        raise Skip("skipped: query step failed")
    r = api.post(
        "/api/v1/query",
        json={"sql": 'SELECT * FROM iceberg.demo."t$snapshots"', "client_tags": [state["tag"]], "max_rows": 10},
    )
    expect(r.status_code == 200, f"POST /query HTTP {r.status_code}: {_short(r.text)}")
    body = r.json()
    expect(not body.get("error"), f"snapshots query error: {body.get('error')}")
    rows = body.get("rows") or []
    expect(len(rows) > 0, "iceberg.demo.t$snapshots returned no rows")
    return f"{len(rows)} snapshot row(s)"


def check_failed_query_error_code(api: httpx.Client, state: dict) -> str:
    tag = f"smoke-err-{uuid.uuid4().hex}"
    r = api.post(
        "/api/v1/query",
        json={"sql": "SELECT * FROM iceberg.nope.t", "client_tags": [tag]},
    )
    expect(r.status_code == 200, f"POST /query HTTP {r.status_code}: {_short(r.text)}")
    expect(bool((r.json() or {}).get("error")), "failing query did not return an error")
    row = poll_query_event(api, tag)
    expect(row.get("state") == "FAILED", f"expected state FAILED, got {row.get('state')}")
    code = row.get("error_code")
    expect(bool(code), "query_events.error_code is empty for a failing query")
    return f"error_code={code}"


def _features(api: httpx.Client) -> list[dict]:
    r = api.get("/api/v1/features", headers={"X-Console-User": SMOKE_USER})
    expect(r.status_code == 200, f"GET /api/v1/features HTTP {r.status_code}")
    body = r.json()
    return body if isinstance(body, list) else body.get("items", [])


def check_features_none_failed(api: httpx.Client, state: dict) -> str:
    features = _features(api)
    state["features"] = features
    failed = [f for f in features if f.get("status") == "failed"]
    expect(not failed, "failed features: " + ", ".join(f"{f.get('id')} ({_short(str(f.get('error')), 80)})" for f in failed))
    ok = [f["id"] for f in features if f.get("status") == "ok"]
    disabled = [f["id"] for f in features if f.get("status") == "disabled"]
    return f"{len(ok)} ok, {len(disabled)} disabled, 0 failed"


def _gettable_routes(openapi: dict, excluded_features: set[str]) -> list[str]:
    """GET paths without path params, skipping routes of features that are not installed."""
    routes: list[str] = []
    for path, ops in (openapi.get("paths") or {}).items():
        if "{" in path or not path.startswith(CORE_PREFIX) or "get" not in ops:
            continue
        segment = path[len(CORE_PREFIX) :].split("/", 1)[0]
        if segment in excluded_features:
            continue
        routes.append(path)
    return sorted(set(routes))


def check_feature_routes(api: httpx.Client, state: dict) -> list[Check]:
    """One check per installed feature: none of its parameterless GET routes returns 5xx."""
    if "features" not in state:
        raise Skip("skipped: features step failed")
    features = state["features"]
    installed = [f["id"] for f in features if f.get("status") == "ok"]
    installed_ids = set(installed)
    not_installed = {f["id"] for f in features if f.get("status") != "ok"}

    r = api.get("/openapi.json")
    expect(r.status_code == 200, f"GET /openapi.json HTTP {r.status_code}")
    openapi = r.json()

    results: list[Check] = []
    all_routes = _gettable_routes(openapi, not_installed)
    for feature_id in installed + ["core"]:
        start = time.monotonic()
        if feature_id == "core":
            # Core routes are every parameterless GET under /api/v1 that does not belong to a feature.
            routes = [p for p in all_routes if p[len(CORE_PREFIX) :].split("/", 1)[0] not in installed_ids]
        else:
            prefix = f"{CORE_PREFIX}{feature_id}"
            routes = [p for p in all_routes if p == prefix or p.startswith(prefix + "/")]
        bad: list[str] = []
        for path in routes:
            try:
                resp = api.get(path, headers={"X-Console-User": SMOKE_USER})
                if resp.status_code >= 500:
                    bad.append(f"{path} -> {resp.status_code}")
            except httpx.HTTPError as exc:
                bad.append(f"{path} -> {type(exc).__name__}")
        ms = int((time.monotonic() - start) * 1000)
        name = f"routes {feature_id}"
        if bad:
            results.append(Check(name, False, "5xx: " + "; ".join(bad), ms))
        else:
            results.append(Check(name, True, f"{len(routes)} GET route(s) without 5xx", ms))
    return results


def check_ui_root(ui: httpx.Client) -> str:
    r = ui.get("/")
    expect(r.status_code == 200, f"GET / HTTP {r.status_code}")
    ctype = r.headers.get("content-type", "")
    expect("text/html" in ctype, f"GET / content-type is {ctype!r}, expected text/html")
    return "200 text/html"


def check_ui_features_json(ui: httpx.Client) -> str:
    r = ui.get("/api/v1/features/", headers={"X-Console-User": SMOKE_USER})
    expect(not (300 <= r.status_code < 400), f"GET /api/v1/features/ redirected ({r.status_code} -> {r.headers.get('location')})")
    expect(r.status_code == 200, f"GET /api/v1/features/ HTTP {r.status_code}")
    expect("application/json" in r.headers.get("content-type", ""), "GET /api/v1/features/ is not JSON")
    body = r.json()
    count = len(body) if isinstance(body, list) else len(body.get("items", []))
    return f"200 application/json, {count} feature(s)"


def _run(name: str, fn, *args) -> Check:
    start = time.monotonic()
    try:
        detail = fn(*args) or ""
        ok = True
    except Skip as exc:
        ok, detail = False, str(exc)
    except Fail as exc:
        ok, detail = False, str(exc)
    except Exception as exc:  # network errors, bad JSON, and so on
        ok, detail = False, f"{type(exc).__name__}: {_short(str(exc))}"
    return Check(name, ok, detail, int((time.monotonic() - start) * 1000))


def run_api_checks(api: httpx.Client) -> list[Check]:
    state: dict = {}
    results = [
        _run("query and query_events", check_query_and_events, api, state),
        _run("iceberg snapshots", check_iceberg_snapshots, api, state),
        _run("failed query error_code", check_failed_query_error_code, api, state),
        _run("features none failed", check_features_none_failed, api, state),
    ]
    results.extend(_run_many("routes", check_feature_routes, api, state))
    return results


def _run_many(name: str, fn, *args) -> list[Check]:
    """Like _run, for checks that return several Check objects."""
    try:
        return fn(*args)
    except Skip as exc:
        return [Check(name, False, str(exc), 0)]
    except Fail as exc:
        return [Check(name, False, str(exc), 0)]
    except Exception as exc:
        return [Check(name, False, f"{type(exc).__name__}: {_short(str(exc))}", 0)]


def run_ui_checks(ui: httpx.Client) -> list[Check]:
    return [
        _run("ui root", check_ui_root, ui),
        _run("ui /api/v1/features/", check_ui_features_json, ui),
    ]


def _print_table(checks: list[Check]) -> None:
    width = max([len(c.name) for c in checks] + [5])
    print(f"{'STATUS':<6}  {'CHECK':<{width}}  {'MS':>6}  DETAIL")
    for c in checks:
        status = "PASS" if c.ok else "FAIL"
        print(f"{status:<6}  {c.name:<{width}}  {c.ms:>6}  {c.detail}")
    failed = sum(1 for c in checks if not c.ok)
    print(f"\n{len(checks) - failed} passed, {failed} failed")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Trino Console end-to-end smoke test")
    parser.add_argument("--api", action="store_true", help="run API checks only (default: API and UI)")
    parser.add_argument("--ui", action="store_true", help="run UI checks only (default: API and UI)")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    parser.add_argument("--api-url", default=os.environ.get("CONSOLE_API_URL", DEFAULT_API_URL))
    parser.add_argument("--ui-url", default=os.environ.get("CONSOLE_UI_URL", DEFAULT_UI_URL))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    run_api = args.api or not args.ui
    run_ui = args.ui or not args.api

    checks: list[Check] = []
    if run_api:
        with httpx.Client(base_url=args.api_url, timeout=REQUEST_TIMEOUT_S) as api:
            checks.extend(run_api_checks(api))
    if run_ui:
        with httpx.Client(base_url=args.ui_url, timeout=REQUEST_TIMEOUT_S, follow_redirects=False) as ui:
            checks.extend(run_ui_checks(ui))

    ok = all(c.ok for c in checks)
    if args.json:
        print(json.dumps({"ok": ok, "checks": [asdict(c) for c in checks]}, indent=2))
    else:
        _print_table(checks)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
