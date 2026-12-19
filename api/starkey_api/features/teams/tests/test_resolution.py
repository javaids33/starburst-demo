"""Pure resolver: golden contract cases plus the ordering and edge rules."""

import pytest

from starkey_api.features.teams.contract import GOLDEN_RESOLUTION, run_golden_case
from starkey_api.features.teams.resolution import (
    UNASSIGNED,
    Mapping,
    build_state,
    resolve,
    validate_mapping,
)


@pytest.mark.parametrize("case", GOLDEN_RESOLUTION, ids=lambda c: c["name"])
def test_golden_contract(case):
    assert run_golden_case(case) == case["expect"]


def test_golden_names_are_unique():
    names = [c["name"] for c in GOLDEN_RESOLUTION]
    assert len(names) == len(set(names))


def test_user_in_two_teams_resolves_to_first_by_name():
    state = build_state(["Finance", "Ops"], [("bob", "Ops"), ("bob", "Finance")])
    assert resolve(state, user="bob") == "Finance"


def test_unassigned_is_the_fallback_even_without_teams():
    assert resolve(build_state([]), user="anyone") == UNASSIGNED


def test_membership_of_unknown_team_is_dropped_by_build_state():
    state = build_state(["Finance"], [("bob", "Ghost"), ("bob", "Finance")])
    assert state.members == {"bob": "Finance"}


def test_mapping_priority_ties_break_on_id():
    state = build_state(
        ["A", "B"],
        mappings=[Mapping("B", "group", "g", priority=5, id=2), Mapping("A", "group", "g", priority=5, id=1)],
    )
    assert resolve(state, user="u", groups=["g"]) == "A"


def test_only_the_first_team_tag_is_considered_when_it_exists():
    state = build_state(["A", "B"])
    assert resolve(state, user="u", client_tags=["team:B", "team:A"]) == "B"


def test_team_tag_is_case_sensitive_and_needs_exact_name():
    state = build_state(["Finance"])
    assert resolve(state, user="u", client_tags=["team:finance"]) == UNASSIGNED


def test_source_prefix_needs_a_source():
    state = build_state(["Ops"], mappings=[Mapping("Ops", "source_prefix", "starkey-", priority=1)])
    assert resolve(state, user="u", source="starkey-jobs") == "Ops"
    assert resolve(state, user="u", source=None) == UNASSIGNED


@pytest.mark.parametrize(
    "match_type,pattern,ok",
    [
        ("user", "alice", True),
        ("user_regex", "^a", True),
        ("user_regex", "([", False),
        ("user_regex", "", False),
        ("group", "ops", True),
        ("nope", "x", False),
    ],
)
def test_validate_mapping(match_type, pattern, ok):
    assert (validate_mapping(match_type, pattern) is None) is ok
