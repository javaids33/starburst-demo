"""Rule translation (pure), status and admin-guarded sync against FakeDb with a faked gateway."""

from __future__ import annotations

import importlib

import httpx
import pytest
import yaml

from console_api.features.gateway_router.rules import build_rules, condition_for, render_yaml
from console_api.testing import FakeDb, app_client

gr = importlib.import_module("console_api.features.gateway_router.router")


def _r(id_, prio, wtype, field, op, pattern, enabled=True):
    return {
        "id": id_, "priority": prio, "name": f"r{id_}", "workload_type": wtype, "match_field": field,
        "match_op": op, "pattern": pattern, "enabled": enabled,
    }  # fmt: skip


RULES = [
    _r(1, 10, "prod_app", "client_tag", "equals", "prod"),
    _r(2, 20, "dashboard", "source", "regex", "^(superset|tableau)"),
    _r(3, 30, "workflow", "source", "regex", "^(airflow|dbt)"),
    _r(4, 50, "adhoc", "source", "prefix", "trino-cli"),
    _r(5, 60, "adhoc", "query_type", "equals", "SELECT"),
    _r(6, 70, "unknown", "source", "equals", "x"),
    _r(7, 80, "dashboard", "source", "equals", "off", enabled=False),
]


def test_build_rules_maps_groups_and_skips_unroutable():
    built, skipped = build_rules(RULES)
    assert [b["priority"] for b in built] == [10, 20, 30, 50]
    groups = [b["actions"][0] for b in built]
    assert groups[0].endswith('"dashboards")') and groups[1].endswith('"dashboards")')
    assert groups[2].endswith('"adhoc")') and groups[3].endswith('"adhoc")')
    assert {s["id"] for s in skipped} == {5, 6}  # query_type is invisible to the gateway; unknown is unmapped


def test_rules_are_mutually_exclusive_first_match():
    built, _ = build_rules(RULES)
    conds = [b["condition"] for b in built]
    assert "!(" not in conds[0]
    assert conds[3].count("!(") == 3  # the last rule excludes the three before it


def test_conditions_use_headers_and_escape():
    c = condition_for(_r(1, 1, "dashboard", "source", "regex", r'^(a|b)"x\d'))
    assert 'request.getHeader("X-Trino-Source") != null' in c
    assert "x" + chr(92) * 2 + "d" in c and chr(92) + '"x' in c  # quote and backslash escaped for MVEL
    tag = condition_for(_r(2, 1, "prod_app", "client_tag", "equals", "prod"))
    assert "X-Trino-Client-Tags" in tag and "(^|,)" in tag
    assert condition_for(_r(3, 1, "adhoc", "query_type", "equals", "SELECT")) is None


def test_render_yaml_roundtrip_and_empty_default():
    built, _ = build_rules(RULES)
    docs = list(yaml.safe_load_all(render_yaml(built)))
    assert len(docs) == 4 and all({"name", "priority", "condition", "actions"} <= set(d) for d in docs)
    assert docs[0]["condition"] == built[0]["condition"]
    empty = list(yaml.safe_load_all(render_yaml([])))
    assert len(empty) == 1 and empty[0]["condition"] == "true"


def _db():
    return FakeDb().when(r"FROM workload_classifier_rules", RULES).when(r"INSERT INTO gateway_router_syncs", [])


BACKENDS = [
    {"name": "trino", "proxyTo": "http://trino:8080", "routingGroup": "adhoc", "active": True},
    {"name": "trino-prod", "proxyTo": "http://trino-prod:8080", "routingGroup": "dashboards", "active": True},
]  # fmt: skip


async def test_status_with_and_without_gateway(monkeypatch, tmp_path):
    monkeypatch.setenv("CONSOLE_GATEWAY_RULES_FILE", str(tmp_path / "rules.yml"))

    async def ok():
        return BACKENDS

    async def down():
        raise httpx.ConnectError("refused")

    async with app_client(["workload_classifier", "gateway_router"], db=_db(), user="bob") as c:
        monkeypatch.setattr(gr, "fetch_backends", ok)
        body = (await c.get("/api/v1/gateway_router/status")).json()
        assert body["enabled"] is True and [b["name"] for b in body["backends"]] == ["trino", "trino-prod"]
        assert body["backends"][1]["routing_group"] == "dashboards"
        assert body["rules_file_exists"] is False and body["in_sync"] is False and len(body["rules"]) == 4
        monkeypatch.setattr(gr, "fetch_backends", down)
        body = (await c.get("/api/v1/gateway_router/status/")).json()
        assert body["enabled"] is False and body["backends"] == [] and "ConnectError" in body["error"]


async def test_sync_admin_only_then_in_sync(monkeypatch, tmp_path):
    path = tmp_path / "sub" / "rules.yml"
    monkeypatch.setenv("CONSOLE_GATEWAY_RULES_FILE", str(path))

    async def ok():
        return BACKENDS

    monkeypatch.setattr(gr, "fetch_backends", ok)
    async with app_client(["workload_classifier", "gateway_router"], db=_db(), user="bob", admins="alice") as c:
        assert (await c.post("/api/v1/gateway_router/sync-rules")).status_code == 403
        assert not path.exists()
        r = await c.post("/api/v1/gateway_router/sync-rules", headers={"X-Console-User": "alice"})
        assert r.status_code == 200 and r.json()["rule_count"] == 4
        assert len(list(yaml.safe_load_all(path.read_text()))) == 4
        assert (await c.get("/api/v1/gateway_router/status")).json()["in_sync"] is True


async def test_sync_unwritable_is_503(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setenv("CONSOLE_GATEWAY_RULES_FILE", str(blocker / "rules.yml"))
    async with app_client(["workload_classifier", "gateway_router"], db=_db(), user="alice", admins="alice") as c:
        assert (await c.post("/api/v1/gateway_router/sync-rules")).status_code == 503


@pytest.mark.parametrize("path", ["/api/v1/gateway_router", "/api/v1/gateway_router/", "/api/v1/gateway_router/rules"])
async def test_root_and_rules_routes(path, monkeypatch, tmp_path):
    monkeypatch.setenv("CONSOLE_GATEWAY_RULES_FILE", str(tmp_path / "r.yml"))

    async def down():
        raise httpx.ConnectError("x")

    monkeypatch.setattr(gr, "fetch_backends", down)
    async with app_client(["workload_classifier", "gateway_router"], db=_db(), user="bob") as c:
        assert (await c.get(path)).status_code == 200
