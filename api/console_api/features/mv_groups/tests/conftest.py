from __future__ import annotations

import itertools
import uuid
from typing import Any

import pytest

from console_api.features.dags.registry_api import DagsService
from console_api.testing.db import make_ctx


class FakeJobs:
    """Stand-in for registry service 'jobs'; tests flip run states with finish()."""

    def __init__(self) -> None:
        self.jobs: dict[str, dict[str, Any]] = {}
        self.runs: dict[str, dict[str, Any]] = {}
        self.enqueued: list[str] = []
        self._seq = itertools.count(1)

    def add(self, name: str) -> str:
        self.jobs[name] = {"id": uuid.uuid4(), "name": name, "owner": "alice", "team": "t"}
        return str(self.jobs[name]["id"])

    def get_job(self, ref: Any) -> dict[str, Any] | None:
        for j in self.jobs.values():
            if str(j["id"]) == str(ref) or j["name"] == ref:
                return j
        return None

    def enqueue_run(self, job_id: Any, trigger: str = "api", params: Any = None, run_as: Any = None,
                    extra_tags: Any = ()) -> str:
        job = self.get_job(job_id)
        assert job is not None
        rid = str(uuid.uuid4())
        self.runs[rid] = {"id": rid, "job_name": job["name"], "state": "queued", "error": None, "outputs": []}
        self.enqueued.append(job["name"])
        return rid

    def get_run(self, run_id: Any) -> dict[str, Any] | None:
        return self.runs.get(str(run_id))

    def cancel_run(self, run_id: Any) -> str:
        self.runs[str(run_id)]["state"] = "cancelled"
        return "cancelled"

    def finish(self, job: str, state: str = "succeeded", error: str | None = None) -> None:
        for r in self.runs.values():
            if r["job_name"] == job and r["state"] in ("queued", "running"):
                r.update(state=state, error=error)
                return
        raise AssertionError(f"no active run of {job}")

    def active(self) -> list[str]:
        return sorted(r["job_name"] for r in self.runs.values() if r["state"] in ("queued", "running"))


class FakeMv:
    """Stand-in for registry service 'managed_mv': staleness by mv id."""

    def __init__(self) -> None:
        self.stale: dict[int, bool] = {}

    def staleness(self, mv_id: Any) -> dict[str, Any]:
        return {"stale": self.stale.get(int(mv_id), True), "sources": []}


@pytest.fixture
def jobs() -> FakeJobs:
    return FakeJobs()


@pytest.fixture
def mvs() -> FakeMv:
    return FakeMv()


@pytest.fixture
def ctx(pg_db: Any, jobs: FakeJobs, mvs: FakeMv) -> Any:
    c = make_ctx(db=pg_db, admins="admin")
    c.registry.register("service", "jobs", jobs)
    c.registry.register("service", "managed_mv", mvs)
    c.registry.register("service", "dags", DagsService(c))
    return c


async def add_mv(ctx: Any, jobs: FakeJobs, name: str, deps: list[str] | None = None) -> int:
    jid = jobs.add(f"mv.iceberg.marts.{name}")
    row = await ctx.db.fetchrow(
        "INSERT INTO managed_mv_defs (catalog, schema_name, name, definition_sql, depends_on, job_id) "
        "VALUES ('iceberg', 'marts', %s, 'SELECT 1', %s, %s) RETURNING id",
        name, deps or [], uuid.UUID(jid),
    )
    return int(row["id"])


def fq(name: str) -> str:
    return f"iceberg.marts.{name}"
