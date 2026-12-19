-- dag_edge_inference: job read/write observations derived from query_events, plus dismissed suggestions.
-- Applied inside schema `console` (search_path).

-- One row per (job, table, direction) observation over the last 30 days. A job is identified by the
-- 'job:<id>' client tag that the jobs feature sets together with 'feature:jobs'. Internal crawls are excluded.
CREATE OR REPLACE VIEW dag_edge_inference_job_io AS
WITH jobs_q AS (
    SELECT e.query_id,
           e.end_time,
           e.output_table,
           e.input_tables,
           substring(t FROM 5) AS job_id
    FROM query_events_completed e
    CROSS JOIN LATERAL unnest(e.client_tags) AS t
    WHERE NOT e.internal
      AND e.state = 'FINISHED'
      AND e.end_time >= now() - interval '30 days'
      AND 'feature:jobs' = ANY (e.client_tags)
      AND t LIKE 'job:%'
)
SELECT job_id, output_table AS fqn, 'write'::text AS direction, query_id, end_time
FROM jobs_q
WHERE output_table IS NOT NULL
UNION ALL
SELECT j.job_id, r.fqn, 'read'::text AS direction, j.query_id, j.end_time
FROM jobs_q j
CROSS JOIN LATERAL unnest(j.input_tables) AS r(fqn);

-- Suggestions the user dismissed. Keys are DAG node keys of the DAG's current graph.
CREATE TABLE IF NOT EXISTS dag_edge_inference_dismissed (
    dag_id       uuid NOT NULL,
    from_key     text NOT NULL,
    to_key       text NOT NULL,
    dismissed_by text,
    dismissed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (dag_id, from_key, to_key)
);
