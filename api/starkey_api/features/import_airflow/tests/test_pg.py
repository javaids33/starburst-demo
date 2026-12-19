"""Real Postgres: jobs + dags + schedules + import_airflow loaded together (pg_db; set STARKEY_TEST_DATABASE_URL)."""

from __future__ import annotations

from typing import Any

import pytest

from starkey_api.testing.db import app_client, make_ctx
from starkey_api.testing.trino import FakeTrino

pytestmark = pytest.mark.pg_features("jobs", "dags", "schedules", "import_airflow")

SRC = b'''
with DAG("pg_etl", schedule="0 3 * * *") as dag:
    a = TrinoOperator(task_id="a", sql="SELECT '{{ ds }}'")
    b = TrinoOperator(task_id="b", sql="SELECT 2")
    c = PythonOperator(task_id="c", python_callable=f)
    a >> b
    chain(b, c)
'''


async def test_apply_end_to_end(pg_db: Any) -> None:
    ctx = make_ctx(db=pg_db, trino=FakeTrino(), admins="admin")
    async with app_client(
        ["jobs", "dags", "schedules", "import_airflow"], ctx=ctx, user="alice", run_migrations=False
    ) as c:
        pv = (await c.post("/api/v1/import_airflow/preview", files=[("files", ("pg_etl.py", SRC))])).json()
        assert pv["summary"]["jobs"] == 3 and pv["summary"]["edges"] == 2
        r = await c.post("/api/v1/import_airflow/apply", json={"dags": pv["dags"], "team": "data"})
        assert r.status_code == 201, r.text
        out = r.json()
        assert out["schedules"] == 1
        dag = (await c.get(f"/api/v1/dags/dags/{out['dags'][0]['dag_id']}")).json()
        assert len(dag["nodes"]) == 3 and len(dag["edges"]) == 2
        job = (await c.get("/api/v1/jobs/jobs/pg_etl__a")).json()
        assert job["statements"][0]["sql"] == "SELECT ${ds}"
        again = await c.post("/api/v1/import_airflow/apply", json={"dags": pv["dags"]})
        assert again.status_code == 409
        assert (await c.get("/api/v1/import_airflow/batches")).json()["total"] == 1
    sched = await pg_db.fetchrow("SELECT cron, target_type, enabled FROM schedules_schedules")
    assert (sched["cron"], sched["target_type"], sched["enabled"]) == ("0 3 * * *", "dag", True)
