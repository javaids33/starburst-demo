"""WorkflowRbacService: grants CRUD, role lookup, authz check, write guard, team bootstrap.

Registered as service 'workflow_rbac' and authz 'workflow_rbac' in on_startup.
"""

from __future__ import annotations

import inspect
from typing import Any

from ...core.deps import is_admin
from ...core.sqlsafe import validate_ident
from . import guard

SOURCE = "starkey-workflow_rbac"
DEFAULT_CATALOG = "iceberg"


class RbacError(Exception):
    status = 400


class RbacNotFound(RbacError):
    status = 404


class RbacInvalid(RbacError):
    status = 422


def _norm(v: Any, what: str) -> str:
    s = str(v or "").strip().lower()
    if s != "*":
        try:
            validate_ident(s)
        except ValueError as e:
            raise RbacInvalid(f"invalid {what}: {v!r}") from e
    return s


class WorkflowRbacService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    @property
    def db(self) -> Any:
        return self.ctx.db

    # ------------------------------------------------------------ roles / authz

    async def members(self, team: str) -> list[dict[str, Any]]:
        svc = self.ctx.registry.service("teams")
        if svc is not None:
            res = svc.members(team)
            return list(await res if inspect.isawaitable(res) else res)
        return await self.db.fetch(
            "SELECT m.user_name, m.role FROM teams_members m JOIN teams_teams t ON t.id = m.team_id "
            "WHERE lower(t.name) = lower(%s)",
            team,
        )

    async def role_of(self, user: str, team: str) -> str | None:
        for m in await self.members(team):
            if str(m["user_name"]).lower() == str(user).lower():
                return m["role"]
        return None

    async def check(self, user: Any, action: str, resource: Any = None) -> bool:
        """authz fn. resource: {'team': name, ...} (or a team name). Settings admins bypass.

        A team without any members is unmanaged (nothing to enforce yet) and everything is allowed; a team
        with members only admits its members, by role: viewer=view, editor=edit+run, admin=manage.
        """
        if is_admin(user, self.ctx.settings):
            return True
        team = resource.get("team") if isinstance(resource, dict) else resource
        if not team:
            return True
        members = await self.members(str(team))
        if not members:
            return True
        role = next((m["role"] for m in members if str(m["user_name"]).lower() == str(user).lower()), None)
        return guard.role_allows(role, action)

    async def can_bootstrap(self, user: Any, team: str) -> bool:
        """Settings admins, or an admin member of the team (unmanaged teams: settings admins only)."""
        if is_admin(user, self.ctx.settings):
            return True
        return await self.role_of(str(user), team) == "admin"

    # ------------------------------------------------------------ grants

    async def list_grants(self, team: str | None = None) -> list[dict[str, Any]]:
        if team:
            return await self.db.fetch(
                "SELECT team, catalog, schema_name, allow_write, created_by, created_at "
                "FROM workflow_rbac_grants WHERE lower(team) = lower(%s) ORDER BY catalog, schema_name",
                team,
            )
        return await self.db.fetch(
            "SELECT team, catalog, schema_name, allow_write, created_by, created_at "
            "FROM workflow_rbac_grants ORDER BY team, catalog, schema_name"
        )

    async def upsert_grant(
        self, team: str, catalog: str, schema_name: str, allow_write: bool = True, by: str | None = None
    ) -> dict[str, Any]:
        team = str(team or "").strip()
        if not team:
            raise RbacInvalid("team is required")
        catalog, schema_name = _norm(catalog, "catalog"), _norm(schema_name, "schema")
        if catalog == "*":
            raise RbacInvalid("catalog cannot be '*'")
        row = await self.db.fetchrow(
            "INSERT INTO workflow_rbac_grants (team, catalog, schema_name, allow_write, created_by) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (team, catalog, schema_name) "
            "DO UPDATE SET allow_write = EXCLUDED.allow_write "
            "RETURNING team, catalog, schema_name, allow_write, created_by, created_at",
            team, catalog, schema_name, bool(allow_write), by,
        )
        return row or {"team": team, "catalog": catalog, "schema_name": schema_name, "allow_write": bool(allow_write)}

    async def delete_grant(self, team: str, catalog: str, schema_name: str) -> int:
        n = await self.db.execute(
            "DELETE FROM workflow_rbac_grants WHERE team = %s AND catalog = %s AND schema_name = %s",
            team, catalog.lower(), schema_name.lower(),
        )
        if not n:
            raise RbacNotFound(f"no grant {team}/{catalog}.{schema_name}")
        return n

    # ------------------------------------------------------------ write guard

    async def check_writes(self, team: str | None, statements: list[Any]) -> list[dict[str, Any]]:
        """Violations (empty = ok). Soft guard; engine enforcement via OPA is deferred. Team None is not judged."""
        if not team:
            return []
        grants = await self.list_grants(team)
        return guard.find_violations(team, statements or [], grants)

    # ------------------------------------------------------------ bootstrap

    async def bootstrap(self, team: str, user: str, catalog: str = DEFAULT_CATALOG) -> dict[str, Any]:
        teams = self.ctx.registry.service("teams")
        if teams is not None:
            row = teams.team_by_name(team)
            row = await row if inspect.isawaitable(row) else row
            if not row:
                raise RbacNotFound(f"team not found: {team}")
        try:
            schema = guard.team_schema(team)
        except ValueError as e:
            raise RbacInvalid(str(e)) from e
        catalog = _norm(catalog, "catalog")
        if self.ctx.trino is None:
            raise RbacError("trino is unavailable; cannot create the team schema")
        sql = f"CREATE SCHEMA IF NOT EXISTS {catalog}.{schema}"
        await self.ctx.trino.execute_checked(sql, user=user, source=SOURCE)
        grant = await self.upsert_grant(team, catalog, schema, True, by=user)
        return {"team": team, "catalog": catalog, "schema": schema, "sql": sql, "grant": grant}
