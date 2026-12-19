"""GOLDEN team-resolution contract. Dependents (chargeback, notify, ...) import this in their own tests.

Each case: {name, state, input, expect}. `state` is the shape read by resolution.state_from_dict; `input` are the
keyword arguments of resolution.resolve (also TeamsService.resolve_team). Use:

    from console_api.features.teams.contract import GOLDEN_RESOLUTION, run_golden_case
    @pytest.mark.parametrize("case", GOLDEN_RESOLUTION, ids=lambda c: c["name"])
    def test_resolution(case): assert run_golden_case(case) == case["expect"]

Changing an existing expectation is a contract break: add a new case instead.
"""

from __future__ import annotations

from typing import Any

from .resolution import resolve, state_from_dict

_BASE_TEAMS = ["Finance", "Ops", "Unassigned"]

GOLDEN_RESOLUTION: list[dict[str, Any]] = [
    {
        "name": "tag beats mapping and membership",
        "state": {
            "teams": _BASE_TEAMS,
            "members": {"alice": "Finance"},
            "mappings": [{"team": "Ops", "match_type": "user", "pattern": "alice", "priority": 10}],
        },
        "input": {"user": "alice", "client_tags": ["team:Finance"], "source": "console-ui"},
        "expect": "Finance",
    },
    {
        "name": "mapping beats membership",
        "state": {
            "teams": _BASE_TEAMS,
            "members": {"alice": "Finance"},
            "mappings": [{"team": "Ops", "match_type": "user", "pattern": "alice", "priority": 10}],
        },
        "input": {"user": "alice"},
        "expect": "Ops",
    },
    {
        "name": "membership is the fallback",
        "state": {"teams": _BASE_TEAMS, "members": {"alice": "Finance"}, "mappings": []},
        "input": {"user": "alice"},
        "expect": "Finance",
    },
    {
        "name": "unknown user is Unassigned",
        "state": {"teams": _BASE_TEAMS, "members": {"alice": "Finance"}, "mappings": []},
        "input": {"user": "mallory"},
        "expect": "Unassigned",
    },
    {
        "name": "team tag for a missing team is ignored",
        "state": {"teams": _BASE_TEAMS, "members": {"alice": "Finance"}, "mappings": []},
        "input": {"user": "alice", "client_tags": ["team:Ghost"]},
        "expect": "Finance",
    },
    {
        "name": "first existing team tag wins",
        "state": {"teams": _BASE_TEAMS, "members": {}, "mappings": []},
        "input": {"user": "alice", "client_tags": ["team:Ghost", "team:Ops", "team:Finance"]},
        "expect": "Ops",
    },
    {
        "name": "client_info_group mapping",
        "state": {
            "teams": _BASE_TEAMS,
            "members": {},
            "mappings": [{"team": "Ops", "match_type": "client_info_group", "pattern": "etl", "priority": 10}],
        },
        "input": {"user": "svc", "client_info": '{"group": "etl", "pipeline": "nightly"}'},
        "expect": "Ops",
    },
    {
        "name": "client_info that is not JSON never matches",
        "state": {
            "teams": _BASE_TEAMS,
            "members": {},
            "mappings": [{"team": "Ops", "match_type": "client_info_group", "pattern": "etl", "priority": 10}],
        },
        "input": {"user": "svc", "client_info": "group=etl"},
        "expect": "Unassigned",
    },
    {
        "name": "lower priority number wins",
        "state": {
            "teams": _BASE_TEAMS,
            "members": {},
            "mappings": [
                {"team": "Ops", "match_type": "group", "pattern": "analysts", "priority": 50},
                {"team": "Finance", "match_type": "group", "pattern": "analysts", "priority": 20},
            ],
        },
        "input": {"user": "bob", "groups": ["analysts"]},
        "expect": "Finance",
    },
    {
        "name": "group mapping",
        "state": {
            "teams": _BASE_TEAMS,
            "members": {},
            "mappings": [{"team": "Ops", "match_type": "group", "pattern": "ops", "priority": 10}],
        },
        "input": {"user": "carol", "groups": ["staff", "ops"]},
        "expect": "Ops",
    },
    {
        "name": "source_prefix mapping",
        "state": {
            "teams": _BASE_TEAMS,
            "members": {},
            "mappings": [{"team": "Ops", "match_type": "source_prefix", "pattern": "console-job", "priority": 10}],
        },
        "input": {"user": "svc", "source": "console-jobs"},
        "expect": "Ops",
    },
    {
        "name": "catalog mapping",
        "state": {
            "teams": _BASE_TEAMS,
            "members": {},
            "mappings": [{"team": "Finance", "match_type": "catalog", "pattern": "finance_lake", "priority": 10}],
        },
        "input": {"user": "dave", "catalog": "finance_lake"},
        "expect": "Finance",
    },
    {
        "name": "user_regex mapping",
        "state": {
            "teams": _BASE_TEAMS,
            "members": {},
            "mappings": [{"team": "Ops", "match_type": "user_regex", "pattern": "^svc_", "priority": 10}],
        },
        "input": {"user": "svc_etl"},
        "expect": "Ops",
    },
    {
        "name": "invalid user_regex never matches",
        "state": {
            "teams": _BASE_TEAMS,
            "members": {},
            "mappings": [{"team": "Ops", "match_type": "user_regex", "pattern": "([", "priority": 10}],
        },
        "input": {"user": "svc_etl"},
        "expect": "Unassigned",
    },
    {
        "name": "client_tag mapping",
        "state": {
            "teams": _BASE_TEAMS,
            "members": {},
            "mappings": [{"team": "Ops", "match_type": "client_tag", "pattern": "app:etl", "priority": 10}],
        },
        "input": {"user": "svc", "client_tags": ["app:etl"]},
        "expect": "Ops",
    },
    {
        "name": "membership of a missing team is ignored",
        "state": {"teams": _BASE_TEAMS, "members": {"erin": "Ghost"}, "mappings": []},
        "input": {"user": "erin"},
        "expect": "Unassigned",
    },
    {
        "name": "mapping to a missing team is ignored",
        "state": {
            "teams": _BASE_TEAMS,
            "members": {},
            "mappings": [{"team": "Ghost", "match_type": "user", "pattern": "frank", "priority": 1}],
        },
        "input": {"user": "frank"},
        "expect": "Unassigned",
    },
]


def run_golden_case(case: dict[str, Any]) -> str:
    """Resolve one golden case with the pure resolver."""
    return resolve(state_from_dict(case["state"]), **case["input"])
