from __future__ import annotations

import itertools
import uuid
from typing import Any

import pytest

from console_api.testing.db import make_ctx


class FakeJobs:
    """Stand-in for registry service 'jobs'. Tests flip run states with finish()."""

    def __init__(self, names: list[str]):
        self.jobs = {n: {"id": uuid.uuid4(), "name": n, "owner": "alice", "team": "t"} for n in names}
        self.runs: dict[str, dict[str, Any]] = {}
        self.enqueued: list[dict[str, Any]] = []
        self.cancelled: list[str] = []
        self._seq = itertools.count(1)

    def id(self, name: str) -> str:
        return str(self.jobs[name]["id"])

    def get_job(self, ref: Any) -> dict[str, Any] | None:
        for j in self.jobs.values():
            if str(j["id"]) == str(ref) or j["name"] == ref:
                return j
        return None

    def enqueue_run(self, job_id: Any, trigger: str = "api", params: Any = None, run_as: Any = None,
                    extra_tags: Any = ()) -> str:
        job = self.get_job(job_id)
        if job is None:
            raise KeyError(str(job_id))
        rid = str(uuid.uuid4())
        self.runs[rid] = {"id": rid, "job_name": job["name"], "state": "queued", "error": None, "outputs": []}
        self.enqueued.append({"run_id": rid, "job": job["name"], "trigger": trigger, "params": params,
                              "run_as": run_as, "extra_tags": list(extra_tags)})
        return rid

    def get_run(self, run_id: Any) -> dict[str, Any] | None:
        return self.runs.get(str(run_id))

    def cancel_run(self, run_id: Any) -> str:
        self.cancelled.append(str(run_id))
        self.runs[str(run_id)]["state"] = "cancelled"
        return "cancelled"

    def finish(self, job: str, state: str = "succeeded", error: str | None = None,
               outputs: list[str] | None = None) -> str:
        """Finish the oldest unfinished run of `job`."""
        for rid, r in self.runs.items():
            if r["job_name"] == job and r["state"] in ("queued", "running"):
                r.update(state=state, error=error, outputs=outputs or [])
                return rid
        raise AssertionError(f"no active run of {job}")

    def active(self) -> list[str]:
        return [r["job_name"] for r in self.runs.values() if r["state"] in ("queued", "running")]

    def names_enqueued(self) -> list[str]:
        return [e["job"] for e in self.enqueued]


@pytest.fixture
def jobs() -> FakeJobs:
    return FakeJobs(["a", "b", "c", "d"])


@pytest.fixture
def ctx(pg_db: Any, jobs: FakeJobs) -> Any:
    c = make_ctx(db=pg_db, admins="admin")
    c.registry.register("service", "jobs", jobs)
    return c


def nodes(*keys: str, **per: Any) -> list[dict[str, Any]]:
    return [{"key": k, "job_name": k, **per.get(k, {})} for k in keys]


def edges(*pairs: tuple[str, str]) -> list[dict[str, str]]:
    return [{"from": a, "to": b} for a, b in pairs]
