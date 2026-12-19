"""Static analysis tests: no uploaded code is ever executed."""

from __future__ import annotations

from pathlib import Path

from console_api.features.import_airflow import parse


def run(src: str, sql: dict[str, str] | None = None) -> dict:
    files = {"dag.py": src.encode()}
    files.update({k: v.encode() for k, v in (sql or {}).items()})
    return parse.analyze(files)


def edges(d: dict) -> set[tuple[str, str]]:
    return {(e["from"], e["to"]) for e in d["edges"]}


CHAIN3 = '''
from airflow import DAG
from airflow.providers.common.sql.operators.sql import SQLExecuteQueryOperator

with DAG("etl", schedule="0 3 * * *", default_args={"retries": 2}) as dag:
    a = SQLExecuteQueryOperator(task_id="a", sql="INSERT INTO t1 SELECT 1")
    b = SQLExecuteQueryOperator(task_id="b", sql="INSERT INTO t2 SELECT * FROM t1; DELETE FROM t1 WHERE x = ';'")
    c = SQLExecuteQueryOperator(task_id="c", sql=["SELECT 1", "SELECT 2"])
    a >> b >> c
'''


def test_linear_chain_three_jobs_two_edges() -> None:
    out = run(CHAIN3)
    assert out["summary"]["dags"] == 1 and out["summary"]["jobs"] == 3 and out["summary"]["edges"] == 2
    d = out["dags"][0]
    assert d["dag_id"] == "etl" and d["cron"] == "0 3 * * *"
    assert edges(d) == {("a", "b"), ("b", "c")}
    jobs = {j["task_id"]: j for j in d["jobs"]}
    assert len(jobs["b"]["statements"]) == 2  # split on ; but not inside a literal
    assert "';'" in jobs["b"]["statements"][1]["sql"]
    assert len(jobs["c"]["statements"]) == 2
    assert jobs["a"]["retries"] == 2


def test_fan_in_list_and_fan_out() -> None:
    src = '''
with DAG("f", schedule=None) as dag:
    a = TrinoOperator(task_id="a", sql="SELECT 1")
    b = TrinoOperator(task_id="b", sql="SELECT 2")
    c = TrinoOperator(task_id="c", sql="SELECT 3")
    d = TrinoOperator(task_id="d", sql="SELECT 4")
    [a, b] >> c
    c >> [d]
'''
    d = run(src)["dags"][0]
    assert edges(d) == {("a", "c"), ("b", "c"), ("c", "d")}
    assert d["cron"] is None


def test_chain_function_and_lshift() -> None:
    src = '''
from airflow.models.baseoperator import chain
with DAG("c", schedule="@daily") as dag:
    a = PostgresOperator(task_id="a", sql="SELECT 1")
    b = PostgresOperator(task_id="b", sql="SELECT 2")
    c = PostgresOperator(task_id="c", sql="SELECT 3")
    d = PostgresOperator(task_id="d", sql="SELECT 4")
    e = PostgresOperator(task_id="e", sql="SELECT 5")
    chain(a, [b, c], d)
    e << d
'''
    d = run(src)["dags"][0]
    assert edges(d) == {("a", "b"), ("a", "c"), ("b", "d"), ("c", "d"), ("d", "e")}
    assert d["cron"] == "0 0 * * *"


def test_set_upstream_downstream_and_bare_operators() -> None:
    src = '''
dag = DAG(dag_id="s", schedule_interval="@hourly")
a = TrinoOperator(task_id="a", sql="SELECT 1", dag=dag)
b = TrinoOperator(task_id="b", sql="SELECT 2", dag=dag)
c = TrinoOperator(task_id="c", sql="SELECT 3", dag=dag)
a.set_downstream(b)
c.set_upstream([b])
'''
    d = run(src)["dags"][0]
    assert edges(d) == {("a", "b"), ("b", "c")}
    assert d["cron"] == "0 * * * *"


def test_python_operator_stub_and_warning() -> None:
    src = '''
with DAG("p") as dag:
    a = PythonOperator(task_id="py", python_callable=lambda: 1)
    b = SQLExecuteQueryOperator(task_id="b", sql=f"SELECT {x}")
    a >> b
'''
    d = run(src)["dags"][0]
    jobs = {j["task_id"]: j for j in d["jobs"]}
    assert jobs["py"]["stub"] and jobs["py"]["statements"][0]["sql"] == "SELECT 1"
    assert any("PythonOperator" in w for w in jobs["py"]["warnings"])
    assert jobs["b"]["stub"] and any("dynamic" in w for w in jobs["b"]["warnings"])
    assert edges(d) == {("py", "b")}


def test_jinja_params() -> None:
    src = '''
with DAG("j") as dag:
    a = TrinoOperator(task_id="a", sql="DELETE FROM t WHERE d = '{{ ds }}'; "
        "INSERT INTO t SELECT * FROM s WHERE p = {{ ds_nodash }} "
        "AND ts >= '{{ data_interval_start }}' AND ts < '{{data_interval_end}}'")
'''
    j = run(src)["dags"][0]["jobs"][0]
    sqls = [s["sql"] for s in j["statements"]]
    assert sqls[0] == "DELETE FROM t WHERE d = ${ds}"
    assert "${ds_nodash}" in sqls[1] and "${data_interval_start}" in sqls[1] and "${data_interval_end}" in sqls[1]
    assert set(j["params"]) == {"ds", "ds_nodash", "data_interval_start", "data_interval_end"}
    assert j["params"]["ds"]["type"] == "literal"
    assert not j["warnings"]


def test_unsupported_jinja_warns() -> None:
    src = 'with DAG("j") as dag:\n    a = TrinoOperator(task_id="a", sql="SELECT {{ var.value.x }}")\n'
    assert any("Jinja" in w for w in run(src)["dags"][0]["jobs"][0]["warnings"])


def test_sql_file_reference_and_missing() -> None:
    src = '''
with DAG("f") as dag:
    a = SQLExecuteQueryOperator(task_id="a", sql="sql/load.sql")
    b = SQLExecuteQueryOperator(task_id="b", sql="missing.sql")
'''
    d = run(src, {"sql/load.sql": "SELECT '{{ ds }}'; SELECT 2"})["dags"][0]
    jobs = {j["task_id"]: j for j in d["jobs"]}
    assert [s["sql"] for s in jobs["a"]["statements"]] == ["SELECT ${ds}", "SELECT 2"]
    assert jobs["b"]["stub"]
    d = run(src, {"load.sql": "SELECT 9"})["dags"][0]  # matched by basename
    assert d["jobs"][0]["statements"][0]["sql"] == "SELECT 9"


def test_module_constants_and_schedule_forms() -> None:
    src = '''
SQL = "SELECT 42"
ID = "const_dag"
with DAG(ID, schedule=timedelta(hours=6)) as dag:
    a = TrinoOperator(task_id="a", sql=SQL)
'''
    d = run(src)["dags"][0]
    assert d["dag_id"] == "const_dag" and d["cron"] == "0 */6 * * *"
    assert d["jobs"][0]["statements"][0]["sql"] == "SELECT 42"
    d = run('with DAG("x", schedule=timedelta(hours=7)) as dag:\n    pass\n')["dags"][0]
    assert d["cron"] is None and d["warnings"]


def test_side_effects_never_executed(tmp_path: Path) -> None:
    marker = tmp_path / "pwned.txt"
    src = f'''
import os, subprocess
os.system("echo hacked > {marker.as_posix()}")
open(r"{marker.as_posix()}", "w").write("x")
raise SystemExit(3)
with DAG("evil", schedule="@daily") as dag:
    a = SQLExecuteQueryOperator(task_id="a", sql=os.popen("id").read())
'''
    out = run(src)
    assert not marker.exists()
    d = out["dags"][0]
    assert d["jobs"][0]["stub"]


def test_syntax_error_and_no_dag() -> None:
    out = run("def (:\n")
    assert out["dags"] == [] and any("cannot parse" in w for w in out["warnings"])
    out = run("x = 1\n")
    assert out["dags"] == [] and any("no DAG" in w for w in out["warnings"])


def test_dynamic_task_in_loop_warns() -> None:
    src = '''
with DAG("l") as dag:
    for t in ["a", "b"]:
        TrinoOperator(task_id=f"load_{t}", sql="SELECT 1")
'''
    j = run(src)["dags"][0]["jobs"][0]
    assert any("not a literal" in w for w in j["warnings"]) and any("loop" in w for w in j["warnings"])
