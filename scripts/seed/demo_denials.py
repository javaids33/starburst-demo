#!/usr/bin/env python3
"""Seed real access denials, so the Platform metrics 'access-denied rate' and 'users denied, then retried' show data.

This Trino has no access control, so the only real denials are the console's own. Here seeded (non-admin) users
really call the API, are refused, and some retry correctly. Nothing is inserted into a metrics table: the core request
middleware records every refused request in `core_access_events` and platform_metrics counts them from there.

  1. wrong schema, then the right one   a job writing outside the team's grants is refused by the write guard (422);
                                        the user retries with their own team's schema and it is created (201)
  2. denied, admin adds the grant       same refusal; an admin then grants the schema to the team (POST /grants);
                                        the user retries the identical request and it is created
  3. someone else's team                a job for a team the user is not a member of is refused (403); the user
                                        retries for their own team and it is created
  4. admin-only actions, never retried  refresh / recompute / backfill / create team / grant: 403 (require_admin)
  5. retried and refused again          the same admin-only call twice: a retry that did not succeed

Idempotent: scenarios 1 to 3 are marked by the jobs they create (denial_demo_*) and are skipped when the job exists;
4 and 5 only run when no demo job exists yet (a fresh seed), so a second run adds nothing.

Usage: python scripts/seed/demo_denials.py [--api http://localhost:8700] [--pause 1.0]
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from demo_config import Api, ApiError

JOBS = "/api/v1/jobs/jobs"
PREFIX = "denial_demo_"
REQUIRED = ("jobs", "workflow_rbac", "teams", "platform_metrics")


def job_body(name: str, team: str, schema: str) -> dict[str, Any]:
    table = name.replace(".", "_").replace("-", "_")
    return {"name": name, "team": team, "description": "Demo: created after an access denial.",
            "statements": [{"kind": "sql", "sql": f"CREATE TABLE IF NOT EXISTS iceberg.{schema}.{table} AS SELECT 1 AS x"}]}


@dataclass(frozen=True)
class Retry:
    """user, team, wrong schema -> (optional admin grant) -> right schema."""

    user: str
    team: str
    wrong: str
    right: str
    admin_grant: bool = False  # True: an admin grants `wrong` to the team and the user repeats the same request


RETRIES: tuple[Retry, ...] = (
    Retry("ben.bi", "analytics", "finance_mart", "demo_wf"),
    Retry("eve.etl", "data-eng", "hr_mart", "acme_src"),
    Retry("gina.ledger", "finance", "marketing_mart", "finance_mart"),
    Retry("noah.ads", "marketing", "sales_mart", "sales_mart", admin_grant=True),
    Retry("pat.prod", "product", "support_mart", "support_mart", admin_grant=True),
)
# user, a managed team they are not in, their own team, a schema their own team may write. Members come from
# deploy/seed/teams.json (a team without members is unmanaged and admits everyone, so it cannot refuse anybody).
WRONG_TEAM: tuple[tuple[str, str, str, str], ...] = (
    ("finn.dbt", "finance", "data-eng", "acme_src"),
)
NOT_RETRIED_403: tuple[tuple[str, str, str, dict[str, Any] | None], ...] = (
    ("ana.lyst", "POST", "/api/v1/platform_metrics/refresh", None),
    ("ida.talent", "POST", "/api/v1/platform_metrics/recompute", None),
    ("wren.cfo", "POST", "/api/v1/platform_metrics/capacity/backfill", {"days": 7}),
    ("tara.feat", "POST", "/api/v1/teams", {"name": "denial-demo-team"}),
    ("uma.freight", "POST", "/api/v1/workflow_rbac/grants",
     {"team": "supply-chain", "catalog": "iceberg", "schema_name": "finance_mart", "allow_write": True}),
    ("kai.queue", "POST", f"{JOBS}", job_body(PREFIX + "kai.queue", "finance", "finance_mart")),  # not a finance member
)
RETRIED_AND_REFUSED = ("omar.territory", "POST", "/api/v1/platform_metrics/refresh", None)


@dataclass
class Report:
    denied: int = 0
    retried_ok: int = 0
    retried_refused: int = 0
    grants: int = 0
    skipped: list[str] = field(default_factory=list)

    def line(self) -> dict[str, Any]:
        return {"denied": self.denied, "retried_ok": self.retried_ok, "retried_refused": self.retried_refused,
                "grants_added": self.grants, "skipped": self.skipped}


class Seeder:
    def __init__(self, base: str, pause: float = 1.0) -> None:
        self.base = base
        self.pause = pause
        self.admin = Api(base, "admin")
        self.rep = Report()

    def as_user(self, user: str) -> Api:
        return Api(self.base, user)

    def expect_denied(self, user: str, method: str, path: str, body: Any, codes: tuple[int, ...] = (403, 422)) -> bool:
        """Make the call as `user`; True when it was refused with one of `codes` (a real, recorded denial)."""
        try:
            out = self.as_user(user).call(method, path, body)
        except ApiError as e:
            if e.status in codes:
                self.rep.denied += 1
                return True
            raise
        print(f"  warn: {user} {method} {path} was not refused", file=sys.stderr)
        if path == JOBS and isinstance(out, dict) and out.get("id"):  # never leave a job the demo did not mean to make
            self.admin.call("DELETE", f"{JOBS}/{out['id']}")
        return False

    def retry(self, user: str, path: str, body: Any) -> bool:
        time.sleep(self.pause)
        try:
            self.as_user(user).call("POST", path, body)
        except ApiError as e:
            if e.status in (403, 422):
                self.rep.retried_refused += 1
                return False
            raise
        self.rep.retried_ok += 1
        return True

    def existing_demo_jobs(self) -> set[str]:
        items = (self.admin.get(f"{JOBS}?q={PREFIX.rstrip('_')}") or {}).get("items", [])
        return {j["name"] for j in items if str(j["name"]).startswith(PREFIX)}

    def run(self) -> Report:
        feats = {f["id"] for f in self.admin.get("/api/v1/features") or [] if f.get("status") == "ok"}
        missing = [f for f in REQUIRED if f not in feats]
        if missing:
            print(f"skipped: features not installed: {', '.join(missing)}")
            self.rep.skipped.append("features")
            return self.rep
        have = self.existing_demo_jobs()
        fresh = not have
        for r in RETRIES:
            name = PREFIX + r.user
            if name in have:
                self.rep.skipped.append(name)
                continue
            if not self.expect_denied(r.user, "POST", JOBS, job_body(name, r.team, r.wrong), (422,)):
                continue
            if r.admin_grant:
                self.admin.call("POST", "/api/v1/workflow_rbac/grants",
                                {"team": r.team, "catalog": "iceberg", "schema_name": r.wrong, "allow_write": True})
                self.rep.grants += 1
                self.retry(r.user, JOBS, job_body(name, r.team, r.wrong))
            else:
                self.retry(r.user, JOBS, job_body(name, r.team, r.right))
        for user, other, own, schema in WRONG_TEAM:
            name = PREFIX + user
            if name in have:
                self.rep.skipped.append(name)
                continue
            if self.expect_denied(user, "POST", JOBS, job_body(name, other, schema), (403,)):
                self.retry(user, JOBS, job_body(name, own, schema))
        if fresh:
            for user, method, path, body in NOT_RETRIED_403:
                self.expect_denied(user, method, path, body, (403,))
            user, method, path, body = RETRIED_AND_REFUSED
            if self.expect_denied(user, method, path, body, (403,)):
                time.sleep(self.pause)
                if self.expect_denied(user, method, path, body, (403,)):
                    self.rep.retried_refused += 1
        else:
            self.rep.skipped.append("admin-only scenarios")
        return self.rep


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", default="http://localhost:8700")
    ap.add_argument("--pause", type=float, default=1.0, help="seconds between a denial and the retry")
    a = ap.parse_args()
    try:
        rep = Seeder(a.api, a.pause).run()
    except ApiError as e:
        print(f"demo_denials failed: {e}", file=sys.stderr)
        return 1
    print(rep.line())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
