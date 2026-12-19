# import_airflow: Import Airflow SQL DAGs by static AST analysis

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 3 |
| Low-hanging fruit | no |
| Depends on | [jobs_api](jobs_api.md), [dags](dags.md), [schedules](schedules.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Better import

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/import_airflow/`
- `ui/src/features/import_airflow/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API (/api/v1/import_airflow)
POST /preview with .py (+ .sql) files. Python `ast` only -- never exec/import uploaded code. Detect DAG(...) / with DAG(...): dag_id,
schedule/schedule_interval -> cron (@daily -> '0 0 * * *', ...). Tasks: SQLExecuteQueryOperator, TrinoOperator, PostgresOperator with literal sql= or an uploaded .sql path.
Dependencies: a >> b, [a, b] >> c, set_upstream/set_downstream, chain(). PythonOperator/dynamic/XCom -> stub job 'SELECT 1' + warning.
{{ ds }}, ds_nodash, data_interval_start/end -> ${ds}-style params. POST /apply creates jobs, DAG, schedule. Table import_airflow_batches.
## UI ('workflows/import/airflow', parent workflow_ui)
## Acceptance
- [ ] a >> b >> c -> 3 jobs 2 edges; [a,b] >> c and chain(); PythonOperator stub warning; os.system side effect never executed (test); '0 3 * * *' creates a schedule.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.
