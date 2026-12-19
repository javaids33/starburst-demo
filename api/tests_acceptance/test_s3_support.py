"""Shared helpers for the section 3 (workload intelligence and cost) acceptance tests."""

from __future__ import annotations

import uuid
from typing import Any

SCHEMA = "accept_s3"


def uid() -> str:
    return uuid.uuid4().hex[:6]


def heavy_sql(alias: str, n: int) -> str:
    """tpch.sf1.lineitem x n: ~1.2s for n=1, ~1.8s for n=5, ~5s for n=40. The literal n is normalised away, so every
    n shares one fingerprint per alias (the alias makes the fingerprint unique per test run)."""
    return (f"SELECT count(DISTINCT orderkey * 7 + y) AS {alias} FROM tpch.sf1.lineitem "
            f"CROSS JOIN unnest(sequence(1, {n})) b(y)")


def items(resp: Any) -> list[dict[str, Any]]:
    return resp["items"] if isinstance(resp, dict) else resp


def ensure_team(api: Any, name: str, budget: float | None = None) -> dict[str, Any]:
    teams = api.json_ok("GET", "/api/v1/teams")["items"]
    team = next((t for t in teams if t["name"] == name), None)
    if team is None:
        team = api.json_ok("POST", "/api/v1/teams", json={"name": name, "cost_center": "ACCEPT-S3",
                                                           "monthly_budget_usd": budget})
    elif budget is not None and float(team.get("monthly_budget_usd") or 0) != budget:
        team = api.json_ok("PATCH", f"/api/v1/teams/{team['id']}", json={"monthly_budget_usd": budget})
    return team


def ensure_mapping(api: Any, team: str, match_type: str, pattern: str) -> dict[str, Any]:
    maps = api.json_ok("GET", "/api/v1/teams/mappings", params={"team": team})["items"]
    m = next((x for x in maps if x["match_type"] == match_type and x["pattern"] == pattern), None)
    return m or api.json_ok("POST", "/api/v1/teams/mappings",
                            json={"team": team, "match_type": match_type, "pattern": pattern, "priority": 5})


def ok_json(resp: Any) -> Any | None:
    return resp.json() if resp.status_code == 200 else None
