"""Pure rules and the run.finished handler (no database, no Trino)."""

from __future__ import annotations

from typing import Any

import pytest

from starkey_api.features.iceberg_maintenance import policy as P
from starkey_api.features.iceberg_maintenance import worker
from starkey_api.testing.db import FakeDb, make_ctx


def test_parse_table_is_canonical_and_strict() -> None:
    assert P.parse_table("ICEBERG.Demo.T") == ("iceberg", "demo", "t")
    assert P.canonical_table('iceberg.demo."T"') == "iceberg.demo.t"
    for bad in ("iceberg.demo", "a.b.c.d", "iceberg.demo.t$snapshots", "iceberg.demo.t;drop", ""):
        with pytest.raises(P.PolicyError):
            P.parse_table(bad)


def test_validate_cron() -> None:
    assert P.validate_cron("0 3 * * *") == "0 3 * * *"
    assert P.validate_cron("  ") is None
    assert P.validate_cron(None) is None
    assert P.validate_cron("* * * * *") == "* * * * *"  # once a minute is the allowed minimum
    with pytest.raises(P.PolicyError):
        P.validate_cron("*/30 * * * * *")  # 6-field, every 30 seconds: below the 1-minute minimum
    with pytest.raises(P.PolicyError):
        P.validate_cron("not a cron")


def test_retention_below_seven_days_is_admin_only() -> None:
    with pytest.raises(P.PolicyError):
        P.check_retention(3, is_admin=False)
    assert P.check_retention(3, is_admin=True) == 3
    assert P.check_retention(7, is_admin=False) == 7
    with pytest.raises(P.PolicyError):
        P.check_retention(0, is_admin=True)


def test_statements_for_each_action() -> None:
    t = "iceberg.demo.t"
    assert P.statements_for("optimize", t, 7) == [
        {"kind": "sql", "sql": 'ALTER TABLE "iceberg"."demo"."t" EXECUTE optimize'}
    ]
    assert P.statements_for("expire", t, 14)[0]["sql"] == (
        'ALTER TABLE "iceberg"."demo"."t" EXECUTE expire_snapshots(retention_threshold => \'14d\')'
    )
    assert P.statements_for("orphans", t, 7)[0]["sql"] == (
        'ALTER TABLE "iceberg"."demo"."t" EXECUTE remove_orphan_files(retention_threshold => \'7d\')'
    )


def test_session_only_for_short_retention() -> None:
    assert P.session_for("optimize", 3) == {}
    assert P.session_for("expire", 7) == {}
    assert P.session_for("expire", 3) == {"iceberg.expire_snapshots_min_retention": "3d"}
    assert P.session_for("orphans", 2) == {"iceberg.remove_orphan_files_min_retention": "2d"}


def test_job_spec_is_generated_and_named_per_action() -> None:
    spec = P.job_spec("iceberg.demo.t", "expire", 3, "alice")
    assert spec["name"] == "iceberg_maintenance.iceberg.demo.t.expire"
    assert spec["generated"] is True and spec["generated_by"] == "iceberg_maintenance"
    assert spec["catalog"] == "iceberg" and spec["schema_name"] == "demo"
    assert spec["session"] == {"iceberg.expire_snapshots_min_retention": "3d"}
    assert P.schedule_name("iceberg.demo.t", "expire") == "iceberg_maintenance:iceberg.demo.t:expire"


async def test_handle_finished_stores_optimize_counts() -> None:
    db = FakeDb()
    db.when(r"jsonb_each_text", rows=[{"policy_id": "p1", "action": "optimize"}])
    db.when(r"SELECT 1 FROM iceberg_maintenance_results", rows=[])

    class Jobs:
        async def get_run(self, run_id: Any) -> dict[str, Any]:
            return {"statements": [{"idx": 0, "result": {
                "columns": ["rewritten_data_files_count", "removed_delete_files_count", "added_data_files_count"],
                "rows": [[2, 2, 1]],
            }}]}

    ctx = make_ctx(db=db)
    ctx.registry.register("service", "jobs", Jobs())
    evt = {"target_type": "job", "target_id": "job-1", "run_id": "11111111-1111-1111-1111-111111111111",
           "state": "succeeded", "trigger": "cron", "started_at": None, "finished_at": None, "error": None}
    assert await worker.handle_finished(ctx, evt) == 1
    insert = db.calls("INSERT INTO iceberg_maintenance_results")
    assert len(insert) == 1
    _, args = insert[0]
    assert args[0] == "p1" and args[1] == "optimize"
    stored = args[3].obj
    assert stored["counts"] == {"rewritten_data_files_count": 2, "removed_delete_files_count": 2,
                                "added_data_files_count": 1}
    assert stored["state"] == "succeeded"


async def test_handle_finished_ignores_other_targets_and_duplicates() -> None:
    db = FakeDb()
    ctx = make_ctx(db=db)
    assert await worker.handle_finished(ctx, {"target_type": "dag", "target_id": "x", "run_id": "r"}) == 0
    assert db.calls("jsonb_each_text") == []
    db.when(r"jsonb_each_text", rows=[{"policy_id": "p1", "action": "expire"}])
    db.when(r"SELECT 1 FROM iceberg_maintenance_results", rows=[{"?column?": 1}])
    assert await worker.handle_finished(ctx, {"target_type": "job", "target_id": "j", "run_id": "r",
                                              "state": "failed"}) == 0
    assert db.calls("INSERT INTO iceberg_maintenance_results") == []
