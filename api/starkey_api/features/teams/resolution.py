"""Pure team resolution (no I/O). Shared by TeamsService and the golden contract tests.

Order (FROZEN): 1. client tag 'team:<name>' when the team exists; 2. first mapping by (priority, id) that matches;
3. membership (alphabetically first team when a user belongs to several); 4. 'Unassigned'.

Mapping semantics:
- user             user == pattern
- user_regex       re.search(pattern, user)
- group            pattern in groups (Trino `groups` is empty without a group provider)
- client_tag       pattern in client_tags (exact tag string, e.g. 'app:etl')
- client_info_group  JSON clientInfo has "group" == pattern
- source_prefix    source startswith pattern
- catalog          catalog == pattern
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from collections.abc import Mapping as TMapping
from dataclasses import dataclass, field
from typing import Any

UNASSIGNED = "Unassigned"
TEAM_TAG_PREFIX = "team:"
MATCH_TYPES: tuple[str, ...] = (
    "user",
    "user_regex",
    "group",
    "client_tag",
    "client_info_group",
    "source_prefix",
    "catalog",
)
ROLES: tuple[str, ...] = ("viewer", "editor", "admin")


@dataclass(frozen=True)
class Mapping:
    team: str
    match_type: str
    pattern: str
    priority: int = 100
    id: int = 0


@dataclass(frozen=True)
class TeamState:
    teams: frozenset[str] = frozenset()
    members: TMapping[str, str] = field(default_factory=dict)  # user -> team name
    mappings: tuple[Mapping, ...] = ()


def build_state(
    teams: Iterable[str],
    members: Iterable[tuple[str, str]] = (),
    mappings: Iterable[Mapping] = (),
) -> TeamState:
    """Normalise raw rows: memberships of unknown teams are dropped; the first team per user (by name) wins."""
    names = frozenset(teams)
    member_map: dict[str, str] = {}
    for user, team in sorted(members, key=lambda mt: (mt[1], mt[0])):
        if team in names:
            member_map.setdefault(user, team)
    return TeamState(teams=names, members=member_map, mappings=tuple(mappings))


def state_from_dict(d: TMapping[str, Any]) -> TeamState:
    """Build a TeamState from the JSON-ish shape used by contract.GOLDEN_RESOLUTION.

    {"teams": [...], "members": {user: team}, "mappings": [{team, match_type, pattern, priority?, id?}]}
    """
    mappings = [
        Mapping(
            team=m["team"],
            match_type=m["match_type"],
            pattern=m["pattern"],
            priority=int(m.get("priority", 100)),
            id=int(m.get("id", i + 1)),
        )
        for i, m in enumerate(d.get("mappings", []))
    ]
    return build_state(d.get("teams", []), list((d.get("members") or {}).items()), mappings)


def _client_info_group(client_info: str | None) -> str | None:
    if not client_info:
        return None
    try:
        data = json.loads(client_info)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("group") is None:
        return None
    return str(data["group"])


def _matches(
    m: Mapping,
    *,
    user: str,
    groups: Sequence[str],
    client_tags: Sequence[str],
    source: str | None,
    catalog: str | None,
    client_info: str | None,
) -> bool:
    t, p = m.match_type, m.pattern
    if t == "user":
        return user == p
    if t == "user_regex":
        try:
            return re.search(p, user) is not None
        except re.error:
            return False
    if t == "group":
        return p in groups
    if t == "client_tag":
        return p in client_tags
    if t == "client_info_group":
        return _client_info_group(client_info) == p
    if t == "source_prefix":
        return bool(source) and str(source).startswith(p)
    if t == "catalog":
        return catalog is not None and catalog == p
    return False


def resolve(
    state: TeamState,
    *,
    user: str,
    groups: Sequence[str] = (),
    client_tags: Sequence[str] = (),
    source: str | None = None,
    catalog: str | None = None,
    client_info: str | None = None,
) -> str:
    groups = list(groups or [])
    client_tags = list(client_tags or [])
    for tag in client_tags:
        if tag.startswith(TEAM_TAG_PREFIX):
            name = tag[len(TEAM_TAG_PREFIX) :]
            if name in state.teams:
                return name
    for m in sorted(state.mappings, key=lambda x: (x.priority, x.id)):
        if m.team in state.teams and _matches(
            m,
            user=user,
            groups=groups,
            client_tags=client_tags,
            source=source,
            catalog=catalog,
            client_info=client_info,
        ):
            return m.team
    member_team = state.members.get(user)
    if member_team is not None and member_team in state.teams:
        return member_team
    return UNASSIGNED


def validate_mapping(match_type: str, pattern: str) -> str | None:
    """Return an error message, or None when the mapping is valid."""
    if match_type not in MATCH_TYPES:
        return f"match_type must be one of {', '.join(MATCH_TYPES)}"
    if not pattern or not pattern.strip():
        return "pattern must be non-empty"
    if match_type == "user_regex":
        try:
            re.compile(pattern)
        except re.error as e:
            return f"invalid regex: {e}"
    return None
