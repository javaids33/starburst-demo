#!/usr/bin/env python3
"""Register the shared-catalog teams, map their users, and make chargeback fully loaded.

The shared catalog seeder (shared_catalog.py) simulates traffic from 12 client teams, but chargeback only
knows a user's team through the teams feature. Without this, most queries land in "Unassigned" and the
month's cost shows as idle capacity. Idempotent; talks only to the Trino Console API.

  * creates any missing team with a monthly budget
  * maps every simulated user to its team (match_type user)
  * charges the console's own service users (console, admin, starkey) to the platform team
  * puts acceptance-test users (accept_*) in their own team so they do not clutter reports
  * turns on allocate_idle, so idle cluster capacity is spread across teams by usage
  * re-resolves the team of recent queries

Usage: python scripts/seed/demo_teams.py [--api http://localhost:8700]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from demo_config import Api
from shared_catalog import TEAMS

# Monthly budgets (USD) sized so the demo shows teams under, near and over budget.
BUDGETS = {
    "analytics": 40, "finance": 30, "marketing": 22, "data-eng": 45, "product": 18, "supply-chain": 16,
    "hr-analytics": 5, "support-ops": 15, "sales-ops": 22, "data-science": 26, "exec-reporting": 6, "platform": 60,
}
SERVICE_USERS = ("console", "admin", "starkey")
TEST_TEAM = "acceptance-tests"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--api", default="http://localhost:8700")
    a = ap.parse_args()
    api = Api(a.api, user="admin")

    teams = {t["name"]: t for t in api.get("/api/v1/teams")["items"]}
    mappings = api.get("/api/v1/teams/mappings")["items"]
    have = {(m["team"], m["match_type"], m["pattern"]) for m in mappings}
    made = {"teams": 0, "budgets": 0, "mappings": 0}

    def ensure_team(name: str, budget: float | None) -> None:
        t = teams.get(name)
        if t is None:
            teams[name] = api.call("POST", "/api/v1/teams", {"name": name, "monthly_budget_usd": budget})
            made["teams"] += 1
        elif budget is not None and (t.get("monthly_budget_usd") is None or float(t["monthly_budget_usd"]) != float(budget)):
            api.call("PUT", f"/api/v1/teams/{t['id']}", {"monthly_budget_usd": budget})
            made["budgets"] += 1

    def ensure_mapping(team: str, match_type: str, pattern: str, priority: int) -> None:
        if (team, match_type, pattern) not in have:
            api.call("POST", "/api/v1/teams/mappings", {"team": team, "match_type": match_type, "pattern": pattern, "priority": priority})
            have.add((team, match_type, pattern))
            made["mappings"] += 1

    for name, spec in TEAMS.items():
        ensure_team(name, BUDGETS.get(name))
        for user in spec["users"]:
            ensure_mapping(name, "user", user, 50)
    ensure_team("platform", BUDGETS["platform"])
    for user in SERVICE_USERS:
        ensure_mapping("platform", "user", user, 40)
    ensure_team(TEST_TEAM, None)
    ensure_mapping(TEST_TEAM, "user_regex", "^accept_", 10)

    api.call("PUT", "/api/v1/chargeback/settings", {"allocate_idle": True})
    rr = api.call("POST", "/api/v1/chargeback/reresolve?since=90d", timeout=900)  # ~50k events: minutes, not seconds
    print({**made, "allocate_idle": True, "reresolved": rr})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
