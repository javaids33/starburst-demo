-- import_airflow: one row per applied import of Airflow DAG files.
CREATE TABLE IF NOT EXISTS import_airflow_batches (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    created_by   text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    source_files text[] NOT NULL DEFAULT '{}',
    dags         jsonb NOT NULL DEFAULT '[]'::jsonb,
    job_ids      text[] NOT NULL DEFAULT '{}',
    dag_ids      text[] NOT NULL DEFAULT '{}',
    schedule_ids text[] NOT NULL DEFAULT '{}',
    warnings     jsonb NOT NULL DEFAULT '[]'::jsonb
);
CREATE INDEX IF NOT EXISTS import_airflow_batches_created_ix ON import_airflow_batches (created_at DESC);
