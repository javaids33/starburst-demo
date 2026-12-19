from datetime import UTC, datetime, timedelta

from console_api.features.refresh_history import service
from console_api.testing import FakeDb, app_client, make_ctx

NOW = datetime.now(UTC)


def run(status: str, mins_ago: int, dur: float = 10.0, kind: str = "job", name: str = "j") -> dict:
    s = NOW - timedelta(minutes=mins_ago)
    return {"kind": kind, "name": name, "target_fqn": "iceberg.s.t", "trigger": "cron", "status": status,
            "started_at": s, "ended_at": s + timedelta(seconds=dur), "duration_s": dur, "rows_written": None,
            "error": "boom" if status == "failed" else None, "query_ids": []}


def test_consecutive_failures_success_fail_fail() -> None:
    # oldest first: success, fail, fail
    runs = [run("succeeded", 30), run("failed", 20), run("failed", 10)]
    (item,) = service.summarize(runs, NOW)
    assert item["consecutive_failures"] == 2
    assert item["last_status"] == "failed"
    assert item["last_success_at"] is not None
    assert item["last_error"] == "boom"
    assert item["success_rate_7d"] == 1 / 3


def test_consecutive_zero_after_success() -> None:
    (item,) = service.summarize([run("failed", 30), run("succeeded", 10, dur=4)], NOW)
    assert item["consecutive_failures"] == 0
    assert item["p50_duration_s"] == 4


def _db(views: list[str]) -> FakeDb:
    db = FakeDb().when("information_schema.tables", [{"table_name": v} for v in views])
    return db


async def test_all_sources_missing_renders_empty() -> None:
    async with app_client(["refresh_history"], db=_db([])) as c:
        r = await c.get("/api/v1/refresh_history/runs")
        assert r.status_code == 200 and r.json() == {"items": [], "total": 0}
        r = await c.get("/api/v1/refresh_history/jobs")
        assert r.status_code == 200 and r.json() == {"items": [], "total": 0}


async def test_external_inferred_and_jobs_merge() -> None:
    t = NOW - timedelta(minutes=5)
    db = _db(["jobs_runs_v"]).when("FROM jobs_runs_v", [{
        "job_name": "nightly", "trigger": "cron", "state": "succeeded", "started_at": NOW - timedelta(minutes=9),
        "finished_at": NOW - timedelta(minutes=8), "duration_s": 60.0, "error": None,
        "outputs": ["iceberg.s.t"], "query_ids": ["q1"],
    }]).when("FROM query_events", [
        {"query_id": "q9", "job_name": "airflow_load", "state": "FAILED", "output_table": "iceberg.s.x",
         "written_rows": None, "started_at": t, "end_time": t + timedelta(seconds=3), "wall_s": 3.0,
         "failure_message": "bad"},
    ])
    async with app_client(["refresh_history"], db=db) as c:
        body = (await c.get("/api/v1/refresh_history/runs")).json()
        assert body["total"] == 2
        kinds = {i["kind"]: i for i in body["items"]}
        assert kinds["external"]["status"] == "failed" and kinds["external"]["query_ids"] == ["q9"]
        assert kinds["job"]["query_ids"] == ["q1"]
        jobs = (await c.get("/api/v1/refresh_history/jobs")).json()["items"]
        assert {j["name"]: j["consecutive_failures"] for j in jobs} == {"nightly": 0, "airflow_load": 1}
        assert (await c.get("/api/v1/refresh_history/runs?status=bogus")).status_code == 422


async def test_mv_next_run_from_schedules() -> None:
    db = _db(["managed_mv_refreshes_v", "schedules_schedules"]).when("FROM managed_mv_refreshes_v", [
        {"target_fqn": "iceberg.s.mv", "state": "success", "started_at": NOW, "finished_at": NOW,
         "duration_s": 2.0, "rows_written": 5, "error": None}]).when("FROM schedules_schedules", [
        {"target_name": "iceberg.s.mv", "next_run_at": NOW + timedelta(hours=1)}])
    items = await service.jobs(make_ctx(db=db))
    assert items[0]["kind"] == "mv" and items[0]["last_status"] == "succeeded" and items[0]["next_run"] is not None


async def test_generated_mv_job_is_mv_kind_with_target_rows_and_failed_target_filter() -> None:
    base = {"trigger": "manual", "started_at": NOW, "finished_at": NOW, "duration_s": 1.0,
            "generated": True, "query_ids": []}
    db = _db(["jobs_runs_v"]).when("FROM jobs_runs_v", [
        {**base, "job_name": "mv.iceberg.s.m", "state": "failed", "error": "boom", "outputs": [], "rows_written": None},
        {**base, "job_name": "mv.iceberg.s.m", "state": "succeeded", "error": None, "outputs": ["iceberg.s.m"],
         "rows_written": 5},
    ])
    ctx = make_ctx(db=db)
    runs = await service.collect(ctx, target="iceberg.s.m")
    assert {r["kind"] for r in runs} == {"mv"}
    assert sorted((r["status"], r["target_fqn"], r["rows_written"]) for r in runs) == [
        ("failed", "iceberg.s.m", None), ("succeeded", "iceberg.s.m", 5)]
    assert "substr(r.job_name, 4)" in service.MV_TARGET_SQL
    # the SQL is sent with psycopg parameters, where a bare % is a placeholder error
    assert "%" not in service.MV_TARGET_SQL
