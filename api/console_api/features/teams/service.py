"""TeamsService: registry CRUD, membership, mapping resolution and unmapped-user discovery.

Registered as service 'teams' in on_startup. Other features resolve it lazily:
    svc = ctx.registry.service("teams")  # may be None
    team = await svc.resolve_team(user, groups, client_tags, source, catalog=None, client_info=None)
"""

from __future__ import annotations

import inspect
import logging
from datetime import datetime
from typing import Any

from console_api.core.timeparse import parse_since

from .resolution import (
    MATCH_TYPES,
    ROLES,
    UNASSIGNED,
    Mapping,
    TeamState,
    build_state,
    resolve,
    validate_mapping,
)

log = logging.getLogger("console.teams")

TOPIC = "team.changed"
TEAM_FIELDS = ("name", "cost_center", "monthly_budget_usd", "oncall")


class TeamsError(Exception):
    status = 400


class TeamNotFound(TeamsError):
    status = 404


class TeamConflict(TeamsError):
    status = 409


class TeamInvalid(TeamsError):
    status = 422


class TeamsService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    @property
    def db(self) -> Any:
        return self.ctx.db

    def _publish(self, team: str, action: str) -> None:
        bus = getattr(self.ctx, "bus", None)
        if bus is not None:
            bus.publish(TOPIC, {"team": team, "action": action})

    # ------------------------------------------------------------ resolution

    async def load_state(self) -> TeamState:
        teams = await self.db.fetch("SELECT id, name FROM teams_teams ORDER BY name")
        members = await self.db.fetch(
            "SELECT m.user_name, t.name AS team FROM teams_members m "
            "JOIN teams_teams t ON t.id = m.team_id ORDER BY t.name, m.user_name"
        )
        mappings = await self.db.fetch(
            "SELECT x.id, x.match_type, x.pattern, x.priority, t.name AS team FROM teams_mappings x "
            "JOIN teams_teams t ON t.id = x.team_id"
        )
        return build_state(
            [r["name"] for r in teams],
            [(r["user_name"], r["team"]) for r in members],
            [
                Mapping(
                    team=r["team"],
                    match_type=r["match_type"],
                    pattern=r["pattern"],
                    priority=int(r["priority"]),
                    id=int(r["id"]),
                )
                for r in mappings
            ],
        )

    async def resolve_team(
        self,
        user: str,
        groups: list[str] | tuple[str, ...] = (),
        client_tags: list[str] | tuple[str, ...] = (),
        source: str | None = None,
        catalog: str | None = None,
        client_info: str | None = None,
    ) -> str:
        state = await self.load_state()
        return resolve(
            state,
            user=user,
            groups=list(groups or []),
            client_tags=list(client_tags or []),
            source=source,
            catalog=catalog,
            client_info=client_info,
        )

    async def team_of_user(self, user: str) -> str | None:
        row = await self.db.fetchrow(
            "SELECT t.name FROM teams_members m JOIN teams_teams t ON t.id = m.team_id "
            "WHERE m.user_name = %s ORDER BY t.name LIMIT 1",
            user,
        )
        return row["name"] if row else None

    async def members(self, team: str) -> list[dict[str, Any]]:
        return await self.db.fetch(
            "SELECT m.user_name, m.role FROM teams_members m JOIN teams_teams t ON t.id = m.team_id "
            "WHERE t.name = %s ORDER BY m.user_name",
            team,
        )

    # ------------------------------------------------------------ teams

    async def _team_row(self, team_id: int) -> dict[str, Any] | None:
        return await self.db.fetchrow(
            "SELECT t.id, t.name, t.cost_center, t.monthly_budget_usd, t.oncall, t.created_at, "
            "(SELECT count(*) FROM teams_members m WHERE m.team_id = t.id) AS member_count, "
            "(SELECT count(*) FROM teams_mappings x WHERE x.team_id = t.id) AS mapping_count "
            "FROM teams_teams t WHERE t.id = %s",
            team_id,
        )

    async def team_by_name(self, name: str) -> dict[str, Any] | None:
        return await self.db.fetchrow("SELECT id, name FROM teams_teams WHERE name = %s", name)

    async def list_teams(self) -> list[dict[str, Any]]:
        return await self.db.fetch(
            "SELECT t.id, t.name, t.cost_center, t.monthly_budget_usd, t.oncall, t.created_at, "
            "(SELECT count(*) FROM teams_members m WHERE m.team_id = t.id) AS member_count, "
            "(SELECT count(*) FROM teams_mappings x WHERE x.team_id = t.id) AS mapping_count "
            "FROM teams_teams t ORDER BY t.name"
        )

    async def get_team(self, team_id: int) -> dict[str, Any]:
        row = await self._team_row(team_id)
        if row is None:
            raise TeamNotFound(f"team {team_id} not found")
        return {
            **row,
            "members": await self.members(row["name"]),
            "mappings": await self.list_mappings(team=row["name"]),
        }

    async def create_team(
        self,
        name: str,
        cost_center: str | None = None,
        monthly_budget_usd: float | None = None,
        oncall: str | None = None,
    ) -> dict[str, Any]:
        name = (name or "").strip()
        if not name:
            raise TeamInvalid("name must be non-empty")
        if await self.team_by_name(name):
            raise TeamConflict(f"team {name!r} already exists")
        row = await self.db.fetchrow(
            "INSERT INTO teams_teams (name, cost_center, monthly_budget_usd, oncall) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            name,
            cost_center,
            monthly_budget_usd,
            oncall,
        )
        self._publish(name, "create")
        return await self._team_row(int(row["id"])) or {}

    async def update_team(self, team_id: int, fields: dict[str, Any]) -> dict[str, Any]:
        cur = await self._team_row(team_id)
        if cur is None:
            raise TeamNotFound(f"team {team_id} not found")
        merged = {k: cur[k] for k in TEAM_FIELDS}
        merged.update({k: v for k, v in fields.items() if k in TEAM_FIELDS})
        new_name = str(merged["name"] or "").strip()
        if not new_name:
            raise TeamInvalid("name must be non-empty")
        if new_name != cur["name"]:
            if cur["name"] == UNASSIGNED:
                raise TeamInvalid("the Unassigned team cannot be renamed")
            if await self.team_by_name(new_name):
                raise TeamConflict(f"team {new_name!r} already exists")
        await self.db.execute(
            "UPDATE teams_teams SET name = %s, cost_center = %s, monthly_budget_usd = %s, oncall = %s WHERE id = %s",
            new_name,
            merged["cost_center"],
            merged["monthly_budget_usd"],
            merged["oncall"],
            team_id,
        )
        self._publish(new_name, "update")
        return await self._team_row(team_id) or {}

    async def count_gov_refs(self, team: str) -> int:
        """Governance tag references to `team` via gov_tags.count_team_refs; 0 when gov_tags is not installed."""
        svc = self.ctx.registry.service("gov_tags") if getattr(self.ctx, "registry", None) is not None else None
        fn = getattr(svc, "count_team_refs", None) if svc is not None else None
        if fn is None:
            return 0
        res = fn(team)
        if inspect.isawaitable(res):
            res = await res
        return int(res or 0)

    async def delete_team(self, team_id: int) -> dict[str, Any]:
        cur = await self.db.fetchrow("SELECT id, name FROM teams_teams WHERE id = %s", team_id)
        if cur is None:
            raise TeamNotFound(f"team {team_id} not found")
        name = cur["name"]
        if name == UNASSIGNED:
            raise TeamConflict("the Unassigned team cannot be deleted")
        refs = await self.count_gov_refs(name)
        if refs > 0:
            raise TeamConflict(f"team {name!r} is referenced by {refs} governance tag(s)")
        await self.db.execute("DELETE FROM teams_teams WHERE id = %s", team_id)
        self._publish(name, "delete")
        return {"deleted": name}

    # ------------------------------------------------------------ members

    async def list_members(self, team: str | None = None, user: str | None = None) -> list[dict[str, Any]]:
        where, args = [], []
        if team is not None:
            where.append("t.name = %s")
            args.append(team)
        if user is not None:
            where.append("m.user_name = %s")
            args.append(user)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        return await self.db.fetch(
            "SELECT t.name AS team, m.user_name, m.role FROM teams_members m "
            f"JOIN teams_teams t ON t.id = m.team_id{clause} ORDER BY t.name, m.user_name",
            *args,
        )

    async def upsert_member(self, team: str, user: str, role: str = "viewer") -> dict[str, Any]:
        user = (user or "").strip()
        if not user:
            raise TeamInvalid("user_name must be non-empty")
        if role not in ROLES:
            raise TeamInvalid(f"role must be one of {', '.join(ROLES)}")
        t = await self.team_by_name(team)
        if t is None:
            raise TeamNotFound(f"team {team!r} not found")
        await self.db.execute(
            "INSERT INTO teams_members (team_id, user_name, role) VALUES (%s, %s, %s) "
            "ON CONFLICT (team_id, user_name) DO UPDATE SET role = EXCLUDED.role",
            t["id"],
            user,
            role,
        )
        return {"team": team, "user_name": user, "role": role}

    async def delete_member(self, team: str, user: str) -> int:
        t = await self.team_by_name(team)
        if t is None:
            raise TeamNotFound(f"team {team!r} not found")
        return await self.db.execute("DELETE FROM teams_members WHERE team_id = %s AND user_name = %s", t["id"], user)

    # ------------------------------------------------------------ mappings

    async def list_mappings(self, team: str | None = None) -> list[dict[str, Any]]:
        clause, args = "", []
        if team is not None:
            clause, args = " WHERE t.name = %s", [team]
        return await self.db.fetch(
            "SELECT x.id, t.name AS team, x.match_type, x.pattern, x.priority FROM teams_mappings x "
            f"JOIN teams_teams t ON t.id = x.team_id{clause} ORDER BY x.priority, x.id",
            *args,
        )

    async def _mapping_row(self, mapping_id: int) -> dict[str, Any] | None:
        rows = await self.db.fetch(
            "SELECT x.id, t.name AS team, x.match_type, x.pattern, x.priority FROM teams_mappings x "
            "JOIN teams_teams t ON t.id = x.team_id WHERE x.id = %s",
            mapping_id,
        )
        return rows[0] if rows else None

    async def create_mapping(self, team: str, match_type: str, pattern: str, priority: int = 100) -> dict[str, Any]:
        err = validate_mapping(match_type, pattern)
        if err:
            raise TeamInvalid(err)
        t = await self.team_by_name(team)
        if t is None:
            raise TeamNotFound(f"team {team!r} not found")
        row = await self.db.fetchrow(
            "INSERT INTO teams_mappings (team_id, match_type, pattern, priority) VALUES (%s, %s, %s, %s) RETURNING id",
            t["id"],
            match_type,
            pattern,
            priority,
        )
        return await self._mapping_row(int(row["id"])) or {}

    async def update_mapping(self, mapping_id: int, fields: dict[str, Any]) -> dict[str, Any]:
        cur = await self._mapping_row(mapping_id)
        if cur is None:
            raise TeamNotFound(f"mapping {mapping_id} not found")
        merged = {k: cur[k] for k in ("team", "match_type", "pattern", "priority")}
        merged.update({k: v for k, v in fields.items() if k in merged})
        err = validate_mapping(str(merged["match_type"]), str(merged["pattern"]))
        if err:
            raise TeamInvalid(err)
        t = await self.team_by_name(str(merged["team"]))
        if t is None:
            raise TeamNotFound(f"team {merged['team']!r} not found")
        await self.db.execute(
            "UPDATE teams_mappings SET team_id = %s, match_type = %s, pattern = %s, priority = %s WHERE id = %s",
            t["id"],
            merged["match_type"],
            merged["pattern"],
            merged["priority"],
            mapping_id,
        )
        return await self._mapping_row(mapping_id) or {}

    async def delete_mapping(self, mapping_id: int) -> None:
        n = await self.db.execute("DELETE FROM teams_mappings WHERE id = %s", mapping_id)
        if not n:
            raise TeamNotFound(f"mapping {mapping_id} not found")

    # ------------------------------------------------------------ discovery

    async def unmapped_users(self, since: str = "30d", limit: int = 200) -> list[dict[str, Any]]:
        """Users seen in query_events_completed since `since` whose every observed context resolves to Unassigned.

        Suggestions: a `user` mapping for the user, plus a `group` mapping for each group the user was seen with.
        """
        start: datetime = parse_since(since)
        users = await self.db.fetch(
            "SELECT user_name, count(*) AS queries, max(create_time) AS last_seen, "
            "array_agg(DISTINCT source) FILTER (WHERE source IS NOT NULL) AS sources "
            "FROM query_events_completed WHERE NOT internal AND user_name IS NOT NULL AND create_time >= %s "
            "GROUP BY user_name ORDER BY count(*) DESC LIMIT %s",
            start,
            limit,
        )
        if not users:
            return []
        groups = await self.db.fetch(
            "SELECT DISTINCT user_name, unnest(groups) AS grp FROM query_events_completed "
            "WHERE NOT internal AND user_name IS NOT NULL AND create_time >= %s AND cardinality(groups) > 0",
            start,
        )
        tags = await self.db.fetch(
            "SELECT DISTINCT user_name, unnest(client_tags) AS tag FROM query_events_completed "
            "WHERE NOT internal AND user_name IS NOT NULL AND create_time >= %s AND cardinality(client_tags) > 0",
            start,
        )
        by_user_groups: dict[str, set[str]] = {}
        for r in groups:
            by_user_groups.setdefault(r["user_name"], set()).add(r["grp"])
        by_user_tags: dict[str, set[str]] = {}
        for r in tags:
            by_user_tags.setdefault(r["user_name"], set()).add(r["tag"])

        state = await self.load_state()
        out: list[dict[str, Any]] = []
        for u in users:
            user = u["user_name"]
            user_groups = sorted(by_user_groups.get(user, set()))
            user_tags = sorted(by_user_tags.get(user, set()))
            sources: list[str | None] = list(u["sources"] or []) or [None]
            contexts = [resolve(state, user=user, groups=user_groups, client_tags=user_tags, source=s) for s in sources]
            if any(c != UNASSIGNED for c in contexts):
                continue
            suggested = [{"match_type": "user", "pattern": user}]
            suggested += [{"match_type": "group", "pattern": g} for g in user_groups]
            out.append(
                {
                    "user_name": user,
                    "queries": int(u["queries"]),
                    "last_seen": u["last_seen"],
                    "sources": [s for s in sources if s],
                    "groups": user_groups,
                    "suggested": suggested,
                }
            )
        return out

    # ------------------------------------------------------------ bundle export

    async def export_rows(self) -> dict[str, list[dict[str, Any]]]:
        teams = await self.db.fetch(
            "SELECT name, cost_center, monthly_budget_usd, oncall FROM teams_teams ORDER BY name"
        )
        members = await self.db.fetch(
            "SELECT t.name AS team, m.user_name, m.role FROM teams_members m "
            "JOIN teams_teams t ON t.id = m.team_id ORDER BY t.name, m.user_name"
        )
        mappings = await self.db.fetch(
            "SELECT t.name AS team, x.match_type, x.pattern, x.priority FROM teams_mappings x "
            "JOIN teams_teams t ON t.id = x.team_id ORDER BY t.name, x.priority, x.match_type, x.pattern"
        )
        return {"teams": teams, "members": members, "mappings": mappings}


__all__ = ["MATCH_TYPES", "TeamsError", "TeamsService", "TOPIC"]
