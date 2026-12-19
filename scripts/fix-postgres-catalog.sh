#!/usr/bin/env bash
# Idempotent: re-point the Trino `postgres` catalog at the least-privilege trino_reader role
# (needed on existing volumes, where the seeded catalog still uses the console superuser).
# Run after the api is healthy (the api creates the trino_reader role at startup).
set -euo pipefail
export MSYS_NO_PATHCONV=1
API="${TC_API_URL:-http://localhost:8700}"
TRINO_CONTAINER="${TC_TRINO_CONTAINER:-trino-console-trino-1}"
PW="${TRINO_READER_PASSWORD:-trino_reader}"
for i in $(seq 1 60); do
  curl -fsS "$API/api/v1/health" >/dev/null 2>&1 && break
  [ "$i" = 60 ] && { echo "api not healthy" >&2; exit 1; }
  sleep 2
done
run() { docker exec "$TRINO_CONTAINER" trino --user console-internal --execute "$1"; }
run "DROP CATALOG IF EXISTS postgres"
run "CREATE CATALOG postgres USING postgresql WITH (\"connection-url\" = 'jdbc:postgresql://postgres:5432/console', \"connection-user\" = 'trino_reader', \"connection-password\" = '$PW')"
echo "postgres catalog now uses trino_reader"
