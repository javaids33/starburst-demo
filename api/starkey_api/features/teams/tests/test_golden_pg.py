"""Golden resolution cases run through TeamsService against a real Postgres (pg_db, throwaway schema).

Needs STARKEY_TEST_DATABASE_URL (e.g. postgresql://starkey:starkey@localhost:5433/starkey); skipped otherwise.
"""

import pytest

from starkey_api.features.teams.contract import GOLDEN_RESOLUTION
from starkey_api.features.teams.service import TeamsService
from starkey_api.testing.db import make_ctx


async def _load(svc: TeamsService, state: dict) -> None:
    db = svc.db
    await db.execute("DELETE FROM teams_teams WHERE name <> 'Unassigned'")
    for name in state["teams"]:
        if name != "Unassigned":
            await svc.create_team(name)
    for user, team in state.get("members", {}).items():
        if team in state["teams"]:
            await svc.upsert_member(team, user, "viewer")
    for m in state.get("mappings", []):
        if m["team"] not in state["teams"]:
            continue
        # The API rejects invalid regexes; insert those rows directly to prove the resolver ignores them.
        await db.execute(
            "INSERT INTO teams_mappings (team_id, match_type, pattern, priority) "
            "SELECT id, %s, %s, %s FROM teams_teams WHERE name = %s",
            m["match_type"],
            m["pattern"],
            m.get("priority", 100),
            m["team"],
        )


@pytest.mark.pg_features("teams")
async def test_golden_cases_against_postgres(pg_db):
    svc = TeamsService(make_ctx(db=pg_db))
    for case in GOLDEN_RESOLUTION:
        await _load(svc, case["state"])
        inp = case["input"]
        got = await svc.resolve_team(
            inp["user"],
            inp.get("groups", []),
            inp.get("client_tags", []),
            inp.get("source"),
            inp.get("catalog"),
            inp.get("client_info"),
        )
        assert got == case["expect"], case["name"]
    await pg_db.execute("DELETE FROM teams_teams WHERE name <> 'Unassigned'")


@pytest.mark.pg_features("teams")
async def test_unassigned_seeded_and_view_present(pg_db):
    assert await pg_db.fetchval("SELECT count(*) FROM teams_teams WHERE name = 'Unassigned'") == 1
    assert await pg_db.fetchval("SELECT count(*) FROM teams_user_team") == 0
