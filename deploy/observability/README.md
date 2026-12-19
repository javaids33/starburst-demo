# Observability profile (`obs`, off by default)

Prometheus scrapes the Starkey API exporter; Grafana shows the provisioned "Starkey overview" dashboard.

- Start: `scripts/sk.sh up --profile obs` (or `docker compose --profile obs -f deploy/compose.yaml -f deploy/services/observability.yaml up -d`).
- Prometheus: http://localhost:9090 (target `starkey-api`, path `/api/v1/metrics_export/prometheus`, every 15s).
- Grafana: http://localhost:3100 (admin / starkey, local dev only). Datasource `Prometheus` and dashboard `Starkey overview` are provisioned.
- Stop: remove the `obs` profile from the command; the Prometheus volume `prometheus-data` keeps 7 days of samples.

The exporter itself is part of the API (`api/starkey_api/features/metrics_export`) and needs no profile.
