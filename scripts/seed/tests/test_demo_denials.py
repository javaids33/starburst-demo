"""Unit tests for scripts/seed/demo_denials.py: an in-memory fake of the API decides refusals like the console does."""

from __future__ import annotations

from typing import Any

import demo_denials as d
from demo_config import ApiError

MEMBERS = {"finance": {"fin.fox", "gina.ledger"}, "hr-analytics": {"hugh.people"}, "data-eng": {"eve.etl", "gus.spark"}}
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
        if path == d.JOBS:
            team = body["team"]
            if team in MEMBERS and self.user not in MEMBERS[team]:
                return 403, None
            schema = body["statements"][0]["sql"].split("iceberg.")[1].split(".")[0]
            if schema not in self.w.grants.get(team, set()):
                return 422, None
            self.w.jobs[body["name"]] = body
            return 201, {}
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
    for user in ("ben.bi", "eve.etl", "gina.ledger", "noah.ads", "pat.prod", "gus.spark"):
        seq = [st for u, _, p, st in w.log if u == user and p == d.JOBS]
        assert seq[0] in (403, 422) and seq[-1] == 201, (user, seq)
    assert [st for u, _, _, st in w.log if u == "omar.territory"] == [403, 403]
    assert {n for n in w.jobs} == {d.PREFIX + u for u in ("ben.bi", "eve.etl", "gina.ledger", "noah.ads", "pat.prod", "gus.spark")}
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
