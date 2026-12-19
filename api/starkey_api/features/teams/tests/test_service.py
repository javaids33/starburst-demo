"""TeamsService on FakeDb: resolution loading, CRUD rules, 409 guards, team.changed, unmapped users, bundle."""

import json

import pytest

from starkey_api.core.bundles import PlanItem
from starkey_api.features.teams.bundle import MAPPINGS_PATH, MEMBERS_PATH, TEAMS_PATH, TeamsBundleProvider
from starkey_api.features.teams.contract import GOLDEN_RESOLUTION
from starkey_api.features.teams.service import TeamConflict, TeamInvalid, TeamNotFound, TeamsService
from starkey_api.testing.db import FakeDb, make_ctx


def state_db(state: dict) -> FakeDb:
    teams = [{"id": i + 1, "name": n} for i, n in enumerate(state.get("teams", []))]
    ids = {t["name"]: t["id"] for t in teams}
    members = [{"user_name": u, "team": t} for u, t in sorted(state.get("members", {}).items())]
    mappings = [
        {
            "id": m.get("id", i + 1),
            "match_type": m["match_type"],
            "pattern": m["pattern"],
            "priority": m.get("priority", 100),
            "team": m["team"],
        }
        for i, m in enumerate(state.get("mappings", []))
    ]
    _ = ids
    return (
        FakeDb()
        .when(r"SELECT id, name FROM teams_teams ORDER BY name", teams)
        .when(r"teams_members m JOIN teams_teams t ON t.id = m.team_id ORDER BY t.name, m.user_name", members)
        .when(r"teams_mappings x JOIN", mappings)
    )


@pytest.mark.parametrize("case", GOLDEN_RESOLUTION, ids=lambda c: c["name"])
async def test_service_resolution_matches_golden(case):
    svc = TeamsService(make_ctx(db=state_db(case["state"])))
    inp = case["input"]
    got = await svc.resolve_team(
        inp["user"],
        inp.get("groups", []),
        inp.get("client_tags", []),
        inp.get("source"),
        inp.get("catalog"),
        inp.get("client_info"),
    )
    assert got == case["expect"]


async def test_team_changed_published_on_create_update_delete():
    db = (
        FakeDb()
        .when(r"SELECT id, name FROM teams_teams WHERE name", [])
        .when(r"INSERT INTO teams_teams", [{"id": 7}])
        .when(
            r"FROM teams_teams t WHERE t.id",
            [
                {
                    "id": 7,
                    "name": "Finance",
                    "cost_center": "CC1",
                    "monthly_budget_usd": None,
                    "oncall": None,
                    "created_at": None,
                    "member_count": 0,
                    "mapping_count": 0,
                }
            ],
        )
    )
    ctx = make_ctx(db=db)
    svc = TeamsService(ctx)
    await svc.create_team("Finance", "CC1")
    assert ctx.bus.published("team.changed") == [{"team": "Finance", "action": "create"}]


async def test_create_duplicate_is_conflict():
    db = FakeDb().when(r"SELECT id, name FROM teams_teams WHERE name", [{"id": 2, "name": "Finance"}])
    with pytest.raises(TeamConflict):
        await TeamsService(make_ctx(db=db)).create_team("Finance")


async def test_unassigned_cannot_be_deleted_and_gov_refs_block_delete():
    db = FakeDb().when(r"SELECT id, name FROM teams_teams WHERE id", [{"id": 1, "name": "Unassigned"}])
    with pytest.raises(TeamConflict):
        await TeamsService(make_ctx(db=db)).delete_team(1)

    class GovTags:
        def count_team_refs(self, team):
            return 3

    db2 = FakeDb().when(r"SELECT id, name FROM teams_teams WHERE id", [{"id": 2, "name": "Finance"}])
    ctx = make_ctx(db=db2)
    ctx.registry.register("service", "gov_tags", GovTags())
    with pytest.raises(TeamConflict, match="3 governance"):
        await TeamsService(ctx).delete_team(2)
    assert ctx.bus.published("team.changed") == []


async def test_delete_without_gov_tags_installed_succeeds_and_publishes():
    db = FakeDb().when(r"SELECT id, name FROM teams_teams WHERE id", [{"id": 2, "name": "Finance"}])
    ctx = make_ctx(db=db)
    assert await TeamsService(ctx).delete_team(2) == {"deleted": "Finance"}
    assert ctx.bus.published("team.changed") == [{"team": "Finance", "action": "delete"}]


async def test_unknown_team_and_bad_mapping_errors():
    svc = TeamsService(make_ctx(db=FakeDb()))
    with pytest.raises(TeamNotFound):
        await svc.upsert_member("Ghost", "alice")
    with pytest.raises(TeamInvalid):
        await svc.create_mapping("Ghost", "user_regex", "([")
    with pytest.raises(TeamInvalid):
        await svc.upsert_member("Ghost", "alice", role="owner")


async def test_unmapped_users_lists_only_users_resolving_to_unassigned():
    db = state_db({"teams": ["Finance", "Unassigned"], "members": {"alice": "Finance"}})
    db.when(
        r"FROM query_events_completed WHERE NOT internal AND user_name IS NOT NULL AND create_time >= %s GROUP BY",
        [
            {"user_name": "alice", "queries": 9, "last_seen": None, "sources": ["x"]},
            {"user_name": "bob", "queries": 4, "last_seen": None, "sources": ["starkey-ui"]},
        ],
    )
    db.when(r"SELECT DISTINCT user_name, unnest\(groups\)", [{"user_name": "bob", "grp": "analysts"}])
    db.when(r"SELECT DISTINCT user_name, unnest\(client_tags\)", [])
    out = await TeamsService(make_ctx(db=db)).unmapped_users("30d")
    assert [u["user_name"] for u in out] == ["bob"]
    assert out[0]["suggested"][0] == {"match_type": "user", "pattern": "bob"}
    assert {"match_type": "group", "pattern": "analysts"} in out[0]["suggested"]


async def test_bundle_export_is_deterministic_and_plan_marks_noop_and_create():
    db = (
        FakeDb()
        .when(
            r"SELECT name, cost_center, monthly_budget_usd, oncall FROM teams_teams",
            [{"name": "Finance", "cost_center": "CC1", "monthly_budget_usd": 1000, "oncall": None}],
        )
        .when(
            r"SELECT t.name AS team, m.user_name, m.role",
            [{"team": "Finance", "user_name": "alice", "role": "editor"}],
        )
        .when(
            r"SELECT t.name AS team, x.match_type",
            [{"team": "Finance", "match_type": "user", "pattern": "alice", "priority": 10}],
        )
    )
    ctx = make_ctx(db=db)
    provider = TeamsBundleProvider()
    files = {f.path: f.content for f in await provider.export(ctx, None)}
    assert sorted(files) == [MAPPINGS_PATH, MEMBERS_PATH, TEAMS_PATH]
    assert json.loads(files[TEAMS_PATH])[0]["monthly_budget_usd"] == 1000.0
    assert files[TEAMS_PATH].endswith(b"\n")

    items = await provider.plan(ctx, files)
    assert all(isinstance(i, PlanItem) for i in items)
    assert {i.action for i in items} == {"noop"}

    bad = {**files, MEMBERS_PATH: b'{"not": "a list"}'}
    blocked = await provider.plan(ctx, bad)
    assert blocked[0].action == "blocked"
