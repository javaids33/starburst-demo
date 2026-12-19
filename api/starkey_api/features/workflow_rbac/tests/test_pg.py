"""Postgres-backed grants round trip (needs STARKEY_TEST_DATABASE_URL)."""

from __future__ import annotations

import pytest

from starkey_api.features.workflow_rbac.service import RbacNotFound, WorkflowRbacService
from starkey_api.testing.db import make_ctx


@pytest.mark.pg_features("teams", "workflow_rbac")
async def test_grants_roundtrip_and_roles(pg_db) -> None:
    svc = WorkflowRbacService(make_ctx(db=pg_db))
    await svc.upsert_grant("Sales", "Iceberg", "Team_Sales", True, by="ada")
    await svc.upsert_grant("Sales", "iceberg", "team_sales", False)  # upsert flips allow_write
    rows = await svc.list_grants("sales")
    assert len(rows) == 1 and rows[0]["allow_write"] is False and rows[0]["created_by"] == "ada"
    assert (await svc.check_writes("Sales", ["INSERT INTO iceberg.team_sales.t SELECT 1"]))[0]["schema"] == "team_sales"

    await pg_db.execute("INSERT INTO teams_teams (name) VALUES ('Sales')")
    await pg_db.execute(
        "INSERT INTO teams_members (team_id, user_name, role) "
        "SELECT id, 'ed', 'editor' FROM teams_teams WHERE name = 'Sales'"
    )
    assert await svc.role_of("ED", "Sales") == "editor"
    assert await svc.check("ed", "run", {"team": "Sales"})
    assert not await svc.check("ed", "manage", {"team": "Sales"})

    await svc.delete_grant("Sales", "iceberg", "team_sales")
    with pytest.raises(RbacNotFound):
        await svc.delete_grant("Sales", "iceberg", "team_sales")
