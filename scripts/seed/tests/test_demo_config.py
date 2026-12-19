"""Unit tests for scripts/seed/demo_config.py (no API or Trino needed: the HTTP layer is replaced by an in-memory fake)."""

from __future__ import annotations

import json
from typing import Any

import demo_config
import yaml
from demo_config import ApiError, Section, Seeder, _team_drift

FEATURES = [
    "teams",
    "gov_tags",
    "notify",
    "freshness_sla",
    "quality_checks",
    "impact_analysis",
    "usage",
]


class FakeApi:
    """In-memory stand-in for demo_config.Api: list endpoints, upserts by POST, PUT/PATCH on /<base>/<id>."""

    def __init__(self, features: list[str] | None = None) -> None:
        self.features = FEATURES if features is None else features
        self.rows: dict[str, list[dict[str, Any]]] = {}
        self.objs: dict[str, dict[str, Any]] = {}
        self.writes: list[tuple[str, str]] = []
        self.fail_on: set[str] = set()
        self._next = 1

    def get(self, path: str) -> Any:
        if path == "/api/v1/features":
            return [{"id": f, "status": "ok"} for f in self.features]
        base = path.split("?")[0]
        if base in self.objs:
            return dict(self.objs[base])
        return {"items": [dict(r) for r in self.rows.get(base, [])]}

    def call(self, method: str, path: str, body: Any = None) -> Any:
        base = path.split("?")[0]
        if any(f in path for f in self.fail_on):
            raise ApiError(422, f"rejected {path}")
        self.writes.append((method, path))
        if method == "POST":
            row = {"id": self._next, **(body or {})}
            self._next += 1
            self.rows.setdefault(base, []).append(row)
            return row
        if method in ("PUT", "PATCH"):
            if base.endswith(("/contacts", "/tags", "/settings", "/policy")):
                if base.endswith("/tags"):
                    self.rows.setdefault(base, []).append(
                        {"id": self._next, **(body or {})}
                    )
                    self._next += 1
                else:
                    self.objs[base] = {"fqn": base, **(body or {})}
                return None
            parent, _, rid = base.rpartition("/")
            if rid.isdigit():
                for row in self.rows.get(parent, []):
                    if str(row["id"]) == rid:
                        row.update(body or {})
                        return row
                raise ApiError(404, "not found")
            return None
        raise AssertionError(f"unexpected {method} {path}")


def _config(**extra: Any) -> dict[str, Any]:
    cfg = yaml.safe_load((demo_config.DEFAULT_CONFIG).read_text(encoding="utf-8"))
    cfg.update(extra)
    return cfg


def _run(
    api: FakeApi, *, only: set[str] | None = None, dry_run: bool = False
) -> list[Section]:
    seeder = Seeder(api, _config(), dry_run=dry_run)
    seeder.load_features()
    return seeder.run(only)


SECTIONS = {
    "teams",
    "contacts",
    "tags",
    "notify",
    "freshness_sla",
    "quality_checks",
    "impact",
}


def test_second_run_makes_no_changes() -> None:
    api = FakeApi()
    first = _run(api, only=SECTIONS)
    assert sum(s.changes for s in first) > 0
    assert all(not s.errors for s in first)

    writes_before = len(api.writes)
    second = _run(api, only=SECTIONS)
    assert all(not s.errors for s in second)
    assert sum(s.changes for s in second) == 0, [
        (s.name, s.created, s.updated) for s in second
    ]
    assert len(api.writes) == writes_before


def test_drifted_contacts_are_updated_back() -> None:
    api = FakeApi()
    _run(api, only={"contacts"})
    path = "/api/v1/gov_tags/objects/iceberg.marts/contacts"
    api.objs[path]["oncall"] = "someone-else@example.com"
    sections = _run(api, only={"contacts"})
    assert sections[0].updated == 1
    assert api.objs[path]["oncall"] == "analytics-oncall@example.com"


def test_dry_run_writes_nothing() -> None:
    api = FakeApi()
    sections = _run(api, only=SECTIONS, dry_run=True)
    assert api.writes == []
    assert sum(s.changes for s in sections) > 0


def test_uninstalled_features_are_skipped() -> None:
    api = FakeApi(features=["teams"])
    sections = {
        s.name: s for s in _run(api, only=SECTIONS | {"subscriptions", "health_score"})
    }
    assert sections["teams"].skipped is None
    assert sections["contacts"].skipped and "gov_tags" in sections["contacts"].skipped
    assert (
        sections["subscriptions"].skipped
        and "subscriptions" in sections["subscriptions"].skipped
    )
    assert not any("/api/v1/gov_tags" in p for _, p in api.writes)


def test_errors_are_collected_and_run_continues() -> None:
    api = FakeApi()
    api.fail_on = {"/api/v1/quality_checks/checks"}
    sections = {s.name: s for s in _run(api, only={"quality_checks", "impact"})}
    assert len(sections["quality_checks"].errors) == 3
    assert sections["impact"].created == 3


def test_summarize_exit_status() -> None:
    ok = Section("a", created=2)
    bad = Section("b", errors=["boom"])
    skipped = Section("c", skipped="feature 'x' not installed")
    assert demo_config.summarize([ok, skipped]) == 0
    assert demo_config.summarize([ok, bad]) == 1


def test_team_drift_treats_budget_strings_as_numbers() -> None:
    row = {"cost_center": "CC-1", "monthly_budget_usd": "2500", "oncall": "a@x"}
    want = {"cost_center": "CC-1", "monthly_budget_usd": 2500, "oncall": "a@x"}
    assert not _team_drift(row, want)
    assert _team_drift({**row, "monthly_budget_usd": "2600"}, want)


def test_config_references_existing_teams_file() -> None:
    cfg = _config()
    teams = json.loads(
        (demo_config.ROOT / cfg["teams_file"]).read_text(encoding="utf-8")
    )
    names = {t["name"] for t in teams["teams"]}
    for c in cfg["contacts"]:
        assert c["team"] in names
    for p in cfg["products"]:
        assert p["members"], "products need members"
