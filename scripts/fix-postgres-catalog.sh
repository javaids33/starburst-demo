#!/usr/bin/env bash
# Idempotent: re-point the Trino `postgres` catalog at the least-privilege trino_reader role
# (needed on existing volumes, where the seeded catalog still uses the starkey superuser).
# Run after the api is healthy (the api creates the trino_reader role at startup).
set -euo pipefail
export MSYS_NO_PATHCONV=1
API="${SK_API_URL:-http://localhost:8700}"
TRINO_CONTAINER="${SK_TRINO_CONTAINER:-starkey-trino-1}"
PW="${TRINO_READER_PASSWORD:-trino_reader}"
for i in $(seq 1 60); do
  curl -fsS -o /dev/null "$API/api/v1/health" 2>/dev/null && break
  [ "$i" = 60 ] && { echo "api not healthy" >&2; exit 1; }
  sleep 2
done
run() { docker exec "$TRINO_CONTAINER" trino --user starkey-internal --execute "$1"; }
run "DROP CATALOG IF EXISTS postgres"
run "CREATE CATALOG postgres USING postgresql WITH (\"connection-url\" = 'jdbc:postgresql://postgres:5432/starkey', \"connection-user\" = 'trino_reader', \"connection-password\" = '$PW')"
echo "postgres catalog now uses trino_reader"
