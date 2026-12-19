"""Teams CRUD, members, mappings, bundle export and unmapped-user discovery against real Postgres (pg_db)."""

from datetime import UTC, datetime

import pytest

from starkey_api.features.teams.bundle import TeamsBundleProvider
from starkey_api.features.teams.service import TeamConflict, TeamNotFound, TeamsService
from starkey_api.testing.db import make_ctx


@pytest.mark.pg_features("teams")
async def test_crud_members_mappings_and_cascade(pg_db):
    ctx = make_ctx(db=pg_db)
    svc = TeamsService(ctx)

    fin = await svc.create_team("Finance", "CC-100", 2500.0, "fin-oncall")
    assert fin["name"] == "Finance" and fin["member_count"] == 0
    with pytest.raises(TeamConflict):
        await svc.create_team("Finance")

    await svc.upsert_member("Finance", "alice", "editor")
    await svc.upsert_member("Finance", "alice", "admin")  # upsert changes role
    assert await svc.members("Finance") == [{"user_name": "alice", "role": "admin"}]
    assert await svc.team_of_user("alice") == "Finance"
    assert await svc.team_of_user("nobody") is None

    m = await svc.create_mapping("Finance", "group", "fin_analysts", 20)
    listed = await svc.list_mappings(team="Finance")
    assert [x["pattern"] for x in listed] == ["fin_analysts"]
    updated = await svc.update_mapping(m["id"], {"priority": 5})
    assert updated["priority"] == 5
    assert await svc.resolve_team("bob", groups=["fin_analysts"]) == "Finance"

    renamed = await svc.update_team(fin["id"], {"name": "Treasury"})
    assert renamed["name"] == "Treasury"
    assert await svc.team_by_name("Finance") is None
    assert await svc.resolve_team("alice") == "Treasury"

    with pytest.raises(TeamNotFound):
        await svc.delete_member("Finance", "alice")
    assert await svc.delete_member("Treasury", "alice") == 1

    await svc.delete_team(renamed["id"])
    assert await svc.team_by_name("Treasury") is None
    assert await svc.list_mappings() == []  # cascade removed the mapping
    actions = [e["action"] for e in ctx.bus.published("team.changed")]
    assert actions == ["create", "update", "delete"]


@pytest.mark.pg_features("teams")
async def test_unassigned_cannot_be_deleted_or_renamed(pg_db):
    svc = TeamsService(make_ctx(db=pg_db))
    row = await svc.team_by_name("Unassigned")
    with pytest.raises(TeamConflict):
        await svc.delete_team(row["id"])
    from starkey_api.features.teams.service import TeamInvalid

    with pytest.raises(TeamInvalid):
        await svc.update_team(row["id"], {"name": "Other"})


@pytest.mark.pg_features("teams")
async def test_unmapped_users_and_bundle_roundtrip(pg_db):
    ctx = make_ctx(db=pg_db)
    svc = TeamsService(ctx)
    await svc.create_team("Ops", "CC-9", 10.5, None)
    await svc.upsert_member("Ops", "ops_user", "viewer")
    await svc.create_mapping("Ops", "source_prefix", "starkey-job", 10)

    now = datetime.now(UTC)
    for qid, user, src, groups in [
        ("pgtest_1", "ops_user", "starkey-ui", ["ops"]),
        ("pgtest_2", "stranger", "starkey-ui", ["analysts"]),
    ]:
        await pg_db.execute(
            "INSERT INTO query_events (query_id, user_name, source, groups, client_tags, create_time, completed_seq, "
            "internal) VALUES (%s, %s, %s, %s, '{}', %s, nextval('query_events_completed_seq'), false)",
            qid,
            user,
            src,
            groups,
            now,
        )
    try:
        unmapped = await svc.unmapped_users("1d")
        names = [u["user_name"] for u in unmapped]
        assert "stranger" in names and "ops_user" not in names
        stranger = next(u for u in unmapped if u["user_name"] == "stranger")
        assert {"match_type": "group", "pattern": "analysts"} in stranger["suggested"]

        provider = TeamsBundleProvider()
        files = {f.path: f.content for f in await provider.export(ctx, None)}
        items = await provider.plan(ctx, files)
        assert {i.action for i in items} == {"noop"}
        # Export is stable across calls (deterministic bundle bytes).
        again = {f.path: f.content for f in await provider.export(ctx, None)}
        assert again == files
    finally:
        await pg_db.execute("DELETE FROM query_events WHERE query_id LIKE 'pgtest_%'")
        await pg_db.execute("DELETE FROM teams_teams WHERE name <> 'Unassigned'")
