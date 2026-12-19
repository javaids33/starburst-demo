"""Unit tests for the pure rules engine (no database)."""

from __future__ import annotations

import pytest

from starkey_api.features.workload_classifier.classify import (
    app_name_of,
    classify,
    matches,
    validate_regex,
)

# Mirrors the seed rules in migrations/001_workload_classifier.sql (priority ascending).
SEED = [
    {
        "id": 1,
        "priority": 10,
        "name": "prod",
        "workload_type": "prod_app",
        "match_field": "client_tag",
        "match_op": "equals",
        "pattern": "prod",
        "enabled": True,
        "criticality": "critical",
    },
    {
        "id": 2,
        "priority": 20,
        "name": "bi",
        "workload_type": "dashboard",
        "match_field": "source",
        "match_op": "regex",
        "pattern": "^(superset|tableau|metabase|grafana|powerbi|looker)",
        "enabled": True,
        "criticality": "normal",
    },
    {
        "id": 3,
        "priority": 30,
        "name": "orch",
        "workload_type": "workflow",
        "match_field": "source",
        "match_op": "regex",
        "pattern": "^(airflow|dbt|dagster)",
        "enabled": True,
        "criticality": "normal",
    },
    {
        "id": 4,
        "priority": 31,
        "name": "starkey jobs",
        "workload_type": "workflow",
        "match_field": "source",
        "match_op": "regex",
        "pattern": "^starkey-(jobs|dags|managed_mv|quality_checks|repl)",
        "enabled": True,
        "criticality": "normal",
    },
    {
        "id": 5,
        "priority": 32,
        "name": "orch tags",
        "workload_type": "workflow",
        "match_field": "client_tag",
        "match_op": "regex",
        "pattern": "^(airflow|dbt|dagster)",
        "enabled": True,
        "criticality": "normal",
    },
    {
        "id": 6,
        "priority": 40,
        "name": "app tag",
        "workload_type": "prod_app",
        "match_field": "client_tag",
        "match_op": "prefix",
        "pattern": "app:",
        "enabled": True,
        "criticality": "normal",
    },
    {
        "id": 7,
        "priority": 50,
        "name": "adhoc",
        "workload_type": "adhoc",
        "match_field": "source",
        "match_op": "regex",
        "pattern": "^(trino-cli|starkey-editor|starkey-ui|jupyter|dbeaver)",
        "enabled": True,
        "criticality": "normal",
    },
]


def ev(**kw):
    base = {
        "source": None,
        "client_tags": [],
        "client_info": None,
        "user_name": "alice",
        "user_agent": None,
        "query_type": "SELECT",
    }
    base.update(kw)
    return base


@pytest.mark.parametrize(
    "event, expected",
    [
        (ev(source="superset"), "dashboard"),
        (ev(source="trino-cli"), "adhoc"),
        (ev(source="trino-cli", client_tags=["airflow"]), "workflow"),
        (ev(source="starkey-jobs"), "workflow"),
        (ev(source="superset", client_tags=["prod"]), "prod_app"),
        (ev(source="tableau", client_tags=["app:orders"]), "dashboard"),  # BI source (20) beats app: tag (40)
        (ev(source="something-else"), "unknown"),
        (ev(source=None), "unknown"),
    ],
)
def test_seed_acceptance(event, expected):
    assert classify(SEED, event).workload_type == expected


def test_prod_tag_is_critical():
    c = classify(SEED, ev(source="superset", client_tags=["prod"]))
    assert (c.workload_type, c.criticality, c.rule_id) == ("prod_app", "critical", 1)


def test_unknown_defaults_normal_and_no_rule():
    c = classify(SEED, ev(source="zzz"))
    assert (c.workload_type, c.criticality, c.rule_id, c.rule_name) == ("unknown", "normal", None, None)


def test_first_match_wins_by_priority_not_list_order():
    # adhoc (50) is listed before dashboard (20); the lower priority number must still win for superset
    rules = [dict(SEED[6]), dict(SEED[1])]
    assert classify(rules, ev(source="superset")).workload_type == "dashboard"


def test_disabled_rules_are_skipped():
    rules = [dict(r) for r in SEED]
    rules[6]["enabled"] = False  # adhoc disabled
    assert classify(rules, ev(source="trino-cli")).workload_type == "unknown"


def test_disabled_flag_is_honoured_even_when_rules_are_passed_in():
    rules = [dict(r, enabled=False) for r in SEED]
    assert classify(rules, ev(source="superset")).workload_type == "unknown"


def test_app_tag_beats_client_info_and_source():
    e = ev(source="superset", client_tags=["app:orders"], client_info='{"app": "other"}')
    assert app_name_of(e) == "orders"


def test_client_info_json_app_used_when_no_app_tag():
    assert app_name_of(ev(source="trino-cli", client_info='{"app": "notebook", "v": 1}')) == "notebook"


@pytest.mark.parametrize("ci", ["not json", "[1, 2]", '{"app": 3}', '{"app": ""}', "", None])
def test_client_info_bad_or_non_app_falls_back_to_source(ci):
    assert app_name_of(ev(source="jupyter", client_info=ci)) == "jupyter"


def test_app_name_none_when_nothing_known():
    assert app_name_of(ev()) is None


def test_matches_operators():
    assert matches("equals", "prod", "prod") and not matches("equals", "prod", "prod2")
    assert matches("prefix", "app:", "app:x") and not matches("prefix", "app:", "xapp:")
    assert matches("contains", "lake", "my-lake-job") and not matches("contains", "lake", "warehouse")
    assert matches("regex", "^dbt", "dbt-run") and not matches("regex", "^dbt", "run-dbt")


def test_regex_is_search_and_case_sensitive():
    assert matches("regex", "superset", "x-superset-y")
    assert not matches("regex", "superset", "SUPERSET")


def test_invalid_regex_never_matches_and_is_reported():
    assert matches("regex", "([unclosed", "anything") is False
    assert validate_regex("([unclosed") is not None
    assert validate_regex("^ok$") is None


def test_client_tag_any_tag_may_match():
    assert classify(SEED, ev(client_tags=["x", "prod"])).workload_type == "prod_app"


def test_client_tags_may_be_absent_or_string():
    assert classify(SEED, {"source": "superset"}).workload_type == "dashboard"
    assert classify([{**SEED[0], "id": 1}], {"client_tags": "prod"}).workload_type == "prod_app"


def test_user_and_user_agent_and_query_type_fields():
    rules = [
        {
            "id": 1,
            "priority": 1,
            "name": "u",
            "workload_type": "workflow",
            "match_field": "user",
            "match_op": "equals",
            "pattern": "svc_etl",
            "enabled": True,
            "criticality": "low",
        },
        {
            "id": 2,
            "priority": 2,
            "name": "ua",
            "workload_type": "dashboard",
            "match_field": "user_agent",
            "match_op": "contains",
            "pattern": "Grafana",
            "enabled": True,
            "criticality": "normal",
        },
        {
            "id": 3,
            "priority": 3,
            "name": "qt",
            "workload_type": "adhoc",
            "match_field": "query_type",
            "match_op": "equals",
            "pattern": "SELECT",
            "enabled": True,
            "criticality": "normal",
        },
    ]
    assert classify(rules, ev(user_name="svc_etl")).criticality == "low"
    assert classify(rules, ev(user_agent="Grafana/10")).workload_type == "dashboard"
    assert classify(rules, ev()).workload_type == "adhoc"
