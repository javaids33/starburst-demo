# Observability profile (`obs`, off by default)

Prometheus scrapes the Trino Console API exporter; Grafana shows the provisioned "Trino Console overview" dashboard.

- Start: `scripts/tc.sh up --profile obs` (or `docker compose --profile obs -f deploy/compose.yaml -f deploy/services/observability.yaml up -d`).
- Prometheus: http://localhost:9090 (target `console-api`, path `/api/v1/metrics_export/prometheus`, every 15s).
- Grafana: http://localhost:3100 (admin / console, local dev only). Datasource `Prometheus` and dashboard `Trino Console overview` are provisioned.
- Stop: remove the `obs` profile from the command; the Prometheus volume `prometheus-data` keeps 7 days of samples.

The exporter itself is part of the API (`api/console_api/features/metrics_export`) and needs no profile.
