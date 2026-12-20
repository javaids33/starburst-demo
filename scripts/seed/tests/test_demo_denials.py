"""Unit tests for scripts/seed/demo_denials.py: an in-memory fake of the API decides refusals like the console does."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import demo_denials as d
from demo_config import ApiError

# The real memberships (deploy/seed/teams.json), so the scenarios cannot rely on a member that is not seeded.
_TEAMS_JSON = Path(__file__).resolve().parents[3] / "deploy" / "seed" / "teams.json"
_TEAMS = json.loads(_TEAMS_JSON.read_text(encoding="utf-8"))
MEMBERS: dict[str, set[str]] = {}
for _m in _TEAMS["members"]:
    MEMBERS.setdefault(_m["team"], set()).add(_m["user_name"])
GRANTS = {"analytics": {"demo_wf"}, "data-eng": {"acme_src", "acme"}, "finance": {"finance_mart"}, "marketing": {"demo_wf"},
          "product": {"product_mart"}}


class World:
    def __init__(self, features: list[str] | None = None) -> None:
        self.features = d.REQUIRED if features is None else features
        self.jobs: dict[str, dict[str, Any]] = {}
        self.grants = {k: set(v) for k, v in GRANTS.items()}
        self.log: list[tuple[str, str, str, int]] = []  # user, method, path, status


class FakeApi:
    def __init__(self, world: World, user: str) -> None:
        self.w, self.user = world, user

    def get(self, path: str) -> Any:
        if path == "/api/v1/features":
            return [{"id": f, "status": "ok"} for f in self.w.features]
        return {"items": [{"name": n} for n in self.w.jobs]}

    def call(self, method: str, path: str, body: Any = None, timeout: float = 0) -> Any:
        status, out = self._handle(method, path, body)
        self.w.log.append((self.user, method, path, status))
        if status >= 400:
            raise ApiError(status, "refused")
        return out

    def _handle(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        if path == "/api/v1/workflow_rbac/grants" and self.user == "admin":
            self.w.grants.setdefault(body["team"], set()).add(body["schema_name"])
            return 200, {}
        if path.startswith("/api/v1/platform_metrics") or path in ("/api/v1/teams", "/api/v1/workflow_rbac/grants"):
            return 403, None  # require_admin
        if method == "DELETE" and path.startswith(d.JOBS + "/") and self.user == "admin":
            self.w.jobs = {n: j for n, j in self.w.jobs.items() if j.get("id") != path.rsplit("/", 1)[1]}
            return 204, None
        if path == d.JOBS:
            team = body["team"]
            if team in MEMBERS and self.user not in MEMBERS[team]:
                return 403, None
            schema = body["statements"][0]["sql"].split("iceberg.")[1].split(".")[0]
            if schema not in self.w.grants.get(team, set()):
                return 422, None
            job = {**body, "id": f"j{len(self.w.jobs) + 1}"}
            self.w.jobs[body["name"]] = job
            return 201, job
        raise AssertionError(path)


def run(world: World) -> d.Report:
    s = d.Seeder("http://x", pause=0)
    s.admin = FakeApi(world, "admin")  # type: ignore[assignment]
    s.as_user = lambda u: FakeApi(world, u)  # type: ignore[method-assign,assignment]
    return s.run()


def test_first_run_makes_real_denials_and_some_users_retry_successfully() -> None:
    w = World()
    rep = run(w)
    refused = [(u, p, st) for u, _, p, st in w.log if st in (403, 422) and u != "admin"]
    users = {u for u, _, _ in refused}
    assert len(users) >= 10 and all(u != "admin" for u in users)
    assert rep.retried_ok == 6 and rep.grants == 2 and rep.retried_refused == 1
    # every retry that worked is on the same endpoint as its denial, by the same user, after it
    for user in ("ben.bi", "eve.etl", "gina.ledger", "noah.ads", "pat.prod", "finn.dbt"):
        seq = [st for u, _, p, st in w.log if u == user and p == d.JOBS]
        assert seq[0] in (403, 422) and seq[-1] == 201, (user, seq)
    assert [st for u, _, _, st in w.log if u == "omar.territory"] == [403, 403]
    assert {n for n in w.jobs} == {d.PREFIX + u for u in ("ben.bi", "eve.etl", "gina.ledger", "noah.ads", "pat.prod", "finn.dbt")}
    assert "marketing" in w.grants and {"sales_mart"} <= w.grants["marketing"]  # the admin's grant is real


def test_second_run_adds_no_denials() -> None:
    w = World()
    run(w)
    before = len(w.log)
    rep = run(w)
    assert len(w.log) == before and rep.denied == 0 and "admin-only scenarios" in rep.skipped


def test_missing_features_skip_cleanly() -> None:
    w = World(features=["teams"])
    rep = run(w)
    assert w.log == [] and rep.skipped == ["features"]


def test_every_scenario_targets_a_managed_team() -> None:
    """A team without members admits everyone, so a scenario aimed at one would not be refused."""
    for r in d.RETRIES:
        assert r.user in MEMBERS[r.team], r
    for user, other, own, _ in d.WRONG_TEAM:
        assert user in MEMBERS[own] and other in MEMBERS and user not in MEMBERS[other]
    for user, _, path, body in d.NOT_RETRIED_403:
        if path == d.JOBS:
            assert body["team"] in MEMBERS and user not in MEMBERS[body["team"]]


def test_an_unexpected_success_does_not_leave_a_job() -> None:
    w = World()
    s = d.Seeder("http://x", pause=0)
    s.admin = FakeApi(w, "admin")  # type: ignore[assignment]
    s.as_user = lambda u: FakeApi(w, u)  # type: ignore[method-assign,assignment]
    body = d.job_body(d.PREFIX + "x", "unmanaged-team", "demo_wf")  # no members: admits everyone
    w.grants["unmanaged-team"] = {"demo_wf"}
    assert s.expect_denied("kai.queue", "POST", d.JOBS, body, (403,)) is False
    assert w.jobs == {}
